from __future__ import annotations

from config import api_keys as secrets

import json

import logging
import os
import re
import shutil
import uuid
import zipfile
import time
import tempfile
from pathlib import Path, PurePosixPath

from PyQt5.QtWidgets import (
    QFileDialog, QInputDialog,
)

from core.modpack_service import ModpackImportWorker, inspect_modpack
from core.secure_archive import validate_zip, safe_extract_zip
from core.instance_import import LocalVersionImportWorker
from utils.version_metadata import read_version_metadata
from core.download_control import DownloadTaskControl

log = logging.getLogger("fiercy.ui")



class ImportsMixin:
    """Логика раздела «imports» (вынесена из прежнего монолитного LauncherWindow)."""

    def _start_downloaded_modpack_import(self, archive_path: str, profile_id: str = "",
                                         download_task_id: str = "", project_id: str = ""):
        archive = Path(archive_path)
        if not archive.is_file():
            self._mod_operation_failed("Не удалось найти скачанный файл сборки Modrinth.")
            if download_task_id:
                self._update_download_task(download_task_id, state="failed", details="Не найден архив сборки.")
            return
        try:
            metadata = inspect_modpack(archive)
            if not metadata.get("minecraft_version"):
                raise ValueError("В сборке не указана версия Minecraft.")
            if not profile_id or not self.profile_manager.get(profile_id):
                base_name = " ".join(str(metadata.get("name") or archive.stem).split()).strip()[:42] or "Modrinth сборка"
                name, suffix = base_name, 2
                names = {str(p.get("name", "")).casefold() for p in self.profile_manager.all()}
                while name.casefold() in names:
                    name = f"{base_name[:38]} ({suffix})"
                    suffix += 1
                provider_label = {"modrinth": "Modrinth", "curseforge": "CurseForge", "ftb": "Feed The Beast"}.get(
                    str(metadata.get("format", "modrinth")), str(metadata.get("format", "modrinth")).title())
                created = self.profile_manager.create(
                    name, description=f"Сборка {provider_label}: {metadata.get('name', name)}", kind="modpack",
                    minecraft_version=metadata["minecraft_version"], loader=metadata.get("loader", "vanilla"),
                    loader_version=metadata.get("loader_version", ""), storage_root="shared",
                    modpack_source=metadata.get("format", "modrinth"), modpack_name=metadata.get("name", name),
                    modpack_project_id=project_id,
                )
                profile_id = created["id"]
                self._set_active_profile(profile_id)
            elif project_id:
                self.profile_manager.update(profile_id, modpack_project_id=project_id)
            if project_id:
                instance_meta = self.profile_manager.instance_dir(profile_id) / ".fiercy"
                instance_meta.mkdir(parents=True, exist_ok=True)
                marker = instance_meta / "modpack-provider.json"
                temp_marker = marker.with_suffix(".tmp")
                temp_marker.write_text(json.dumps({
                    "schema": 1, "source": str(metadata.get("format", "modrinth")),
                    "project_id": project_id, "name": str(metadata.get("name") or archive.stem),
                    "installed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                }, ensure_ascii=False, indent=2), encoding="utf-8")
                os.replace(temp_marker, marker)
            self._pending_modpack_download = str(archive)
            self._modpack_profile_id = profile_id
            self._launch_modpack_import_worker(str(archive), profile_id, download_task_id=download_task_id)
        except Exception as exc:
            archive.unlink(missing_ok=True)
            if download_task_id:
                self._update_download_task(download_task_id, state="failed", details=str(exc)[:260])
            self._mod_operation_failed(f"Не удалось подготовить сборку: {exc}")

    def _launch_modpack_import_worker(self, archive_path: str, profile_id: str,
                                      download_task_id: str = ""):
        profile_dir = self.profile_manager.instance_dir(profile_id)
        control = DownloadTaskControl()
        if not download_task_id:
            download_task_id = "modpack-import-" + uuid.uuid4().hex
            profile = self.profile_manager.get(profile_id) or {}
            self._register_download_task(
                download_task_id, f"Импорт сборки: {profile.get('name', Path(archive_path).stem)}",
                "Minecraft, загрузчик, моды и файлы конфигурации",
                control=control, state="downloading",
            )
        else:
            task = self._download_tasks.get(download_task_id, {})
            task.update({"control": control, "can_pause": True, "state": "downloading",
                         "cancel_callback": None,
                         "details": "Устанавливаем Minecraft, загрузчик и содержимое сборки."})
            self._update_download_task(download_task_id, worker=None)
        self._modpack_task_id = download_task_id
        worker = ModpackImportWorker(
            archive_path, str(self.game_root), str(profile_dir),
            str(self.settings.value("game/java_path", "")),
            self.settings.value("game/auto_java", True, type=bool), secrets.curseforge_api_key(), self,
            download_control=control, rate_limiter=self.download_rate_limiter,
        )
        self._download_tasks[download_task_id]["worker"] = worker
        self._download_task_workers[download_task_id] = worker
        worker.progress.connect(self._modpack_progress)
        worker.completed.connect(self._modpack_imported)
        worker.failed.connect(self._modpack_import_failed)
        worker.cancelled.connect(self._modpack_import_cancelled)
        self.modpack_worker = worker
        self._retain_worker(worker)
        self.modpack_progress.setValue(0)
        self.modpack_progress.show()
        self.cancel_modpack_button.show()
        self.mod_status_label.setText("Устанавливаем сборку и её Minecraft/загрузчик…")
        self._schedule_activity_refresh()
        worker.start()

    def import_local_version(self):
        if not self._has_active_profile():
            self._notify("Сборка не выбрана", "Сначала создай профиль, в который импортировать версию.", "info")
            return
        source_root = QFileDialog.getExistingDirectory(self, "Выбери папку .minecraft или папку другого лаунчера",
                                                       str(Path.home()))
        if not source_root:
            return
        versions_dir = Path(source_root) / "versions"
        if not versions_dir.is_dir():
            self._notify("Папка версий не найдена",
                         "В выбранной папке нет каталога versions. Выбери корень .minecraft.", "warning")
            return
        versions = sorted(folder.name for folder in versions_dir.iterdir()
                          if folder.is_dir() and (folder / f"{folder.name}.json").is_file())
        if not versions:
            self._notify("Локальные версии не найдены", "В каталоге versions нет корректных JSON-версий.", "warning")
            return
        version_id, accepted = QInputDialog.getItem(self, "Импорт версии", "Какую локальную версию импортировать?",
                                                    versions, 0, False)
        if not accepted:
            return
        try:
            source_metadata = read_version_metadata(source_root, version_id)
            profile = self.profile_manager.create(
                version_id, description=f"Импортировано из {source_root}", storage_root="shared",
                minecraft_version=source_metadata["minecraft_version"], loader=source_metadata["loader"],
                loader_version=source_metadata["loader_version"], kind="imported",
            )
            self._set_active_profile(profile["id"])
            self._local_import_profile_id = profile["id"]
            worker = LocalVersionImportWorker(source_root, version_id, str(self.game_root),
                                              str(self._instance_dir()), self)
            worker.progress.connect(lambda message: self._set_status(message))
            worker.completed.connect(self._local_version_imported)
            worker.failed.connect(self._mod_operation_failed)
            self.local_import_worker = worker
            self._retain_worker(worker)
            self.mod_status_label.setText(f"Импорт локальной версии {version_id}…")
            worker.start()
        except Exception as exc:
            self._notify("Не удалось создать импортированный профиль", str(exc), "error")

    def _local_version_imported(self, result: dict):
        profile_id = self._local_import_profile_id or self.active_profile_id
        if self.profile_manager.get(profile_id):
            self.profile_manager.update(
                profile_id, installed_version_id=result.get("installed_version_id", ""),
                storage_root="shared", kind="imported",
            )
        self._refresh_profiles()
        self._refresh_profile_setup_controls()
        self._refresh_installed_versions()
        if profile_id == self.active_profile_id:
            self._refresh_mod_list()
        self._notify("Локальная версия импортирована",
                     f"Импортирована {result.get('installed_version_id')}. Моды и миры можно добавить в папку сборки.",
                     "success", 6500)

    def import_modpack(self):
        if self.modpack_worker and self.modpack_worker.isRunning():
            return
        archive_path, _ = QFileDialog.getOpenFileName(
            self, "Импортировать сборку Modrinth", "", "Сборки Modrinth (*.mrpack);;Все файлы (*.*)"
        )
        if not archive_path:
            return
        try:
            metadata = inspect_modpack(archive_path)
            if metadata.get("format") != "modrinth":
                raise ValueError("Поддерживается только формат сборок Modrinth .mrpack.")
            if not metadata.get("minecraft_version"):
                raise ValueError("В манифесте сборки не указана версия Minecraft.")
            profile = self.profile_manager.create(
                metadata["name"], description=f"Импорт сборки: {Path(archive_path).name}",
                minecraft_version=metadata["minecraft_version"], loader=metadata["loader"],
                loader_version=metadata["loader_version"], storage_root="shared",
                modpack_source=metadata["format"], modpack_name=metadata["name"], kind="modpack",
            )
            self._set_active_profile(profile["id"])
            self._modpack_profile_id = profile["id"]
            self._launch_modpack_import_worker(str(archive_path), profile["id"])
        except Exception as exc:
            self._notify("Не удалось прочитать сборку", str(exc), "error", 7000)

    def import_map_zip(self):
        if not self._has_active_profile():
            self._notify("Сборка не выбрана", "Сначала создай или выбери сборку, в которую нужно добавить карту.", "info")
            return
        archive_path, _ = QFileDialog.getOpenFileName(
            self, "Импортировать карту Minecraft", "", "Архив карты (*.zip);;Все файлы (*.*)"
        )
        if not archive_path:
            return

        staging_parent: Path | None = None
        try:
            archive_path = Path(archive_path).expanduser().resolve()
            saves_dir = self._instance_dir() / "saves"
            saves_dir.mkdir(parents=True, exist_ok=True)
            if saves_dir.is_symlink():
                raise ValueError("Папка saves не может быть символической ссылкой.")
            saves_dir = saves_dir.resolve()
            with zipfile.ZipFile(archive_path, "r") as archive:
                entries = validate_zip(archive, max_archive_size=1024**3,
                                       max_total_size=8 * 1024**3, max_file_size=2 * 1024**3,
                                       max_entries=100_000, max_ratio=2500)
                level_entries = [item for item in entries
                                 if PurePosixPath(item.filename.replace("\\", "/")).name.lower() == "level.dat"
                                 and not item.is_dir()]
                if len(level_entries) != 1:
                    raise ValueError("В ZIP должна находиться ровно одна папка мира с файлом level.dat.")
                level_path = PurePosixPath(level_entries[0].filename.replace("\\", "/"))
                prefix = "" if str(level_path.parent) == "." else str(level_path.parent)
                raw_name = (PurePosixPath(prefix).name if prefix else archive_path.stem).strip()
                world_name = re.sub(r"[^A-Za-z0-9._ -]", "_", raw_name)[:64].strip(" .") or "Minecraft World"

                staging_parent = Path(tempfile.mkdtemp(prefix=".fiercy-map-import-", dir=str(saves_dir)))
                stage = staging_parent / "world"
                stage.mkdir()
                safe_extract_zip(archive, stage, strip_prefix=prefix, max_total_size=8 * 1024**3)
                if not (stage / "level.dat").is_file():
                    raise ValueError("После распаковки не найден level.dat. Архив карты повреждён.")

            candidate = world_name
            suffix = 2
            while (saves_dir / candidate).exists():
                candidate = f"{world_name} ({suffix})"
                suffix += 1
            final_path = saves_dir / candidate
            if final_path.is_symlink():
                raise ValueError("Целевая папка мира является символической ссылкой.")
            os.replace(stage, final_path)
            self._refresh_mod_list()
            self._notify("Карта добавлена", f"Мир «{candidate}» установлен в сохранения сборки.", "success")
        except Exception as exc:
            log.exception("Map import failed")
            self._notify("Не удалось импортировать карту", str(exc), "error", 7500)
        finally:
            if staging_parent and staging_parent.exists():
                shutil.rmtree(staging_parent, ignore_errors=True)

    def _modpack_progress(self, value: int, message: str):
        if value >= 0:
            self.modpack_progress.setValue(max(0, min(100, int(value))))
        if getattr(self, "_modpack_task_id", ""):
            self._parse_download_progress(self._modpack_task_id, str(message), int(value))
        self.mod_status_label.setText(message)
        self._set_status(message)

    def cancel_modpack_import(self):
        worker = self.modpack_worker
        if worker is None or not worker.isRunning():
            return
        worker.cancel()
        if self._modpack_task_id:
            self._update_download_task(self._modpack_task_id, state="cancelling", details="Останавливаем импорт сборки…")
        self.cancel_modpack_button.setEnabled(False)
        self.cancel_modpack_button.setText("Остановка…")
        self.mod_status_label.setText("Останавливаем импорт сборки после текущей сетевой операции…")

    def _reset_modpack_controls(self):
        self.cancel_modpack_button.hide()
        self.cancel_modpack_button.setEnabled(True)
        self.cancel_modpack_button.setText("Остановить импорт")
        self.modpack_progress.hide()

    def _modpack_imported(self, metadata: dict):
        task_id = self._modpack_task_id
        profile_id = self._modpack_profile_id or self.active_profile_id
        profile = self.profile_manager.get(profile_id) if profile_id else None
        if not profile:
            self._modpack_import_failed("Профиль сборки не найден. Импорт не был отмечен как завершённый.")
            return
        if (str(profile.get("minecraft_version")) != str(metadata.get("minecraft_version"))
                or str(profile.get("loader")) != str(metadata.get("loader"))):
            self._modpack_import_failed(
                "Версия Minecraft или загрузчик не совпадают с манифестом сборки. "
                "Проверь профиль и повтори импорт."
            )
            return
        try:
            self.profile_manager.update(profile_id, installed_version_id=metadata["installed_version_id"],
                                        storage_root="shared", kind="modpack")
        except Exception as exc:
            log.exception("Не удалось сохранить метаданные установленной сборки")
            self._modpack_import_failed(f"Сборка скачана, но не удалось сохранить профиль: {exc}")
            return
        if task_id:
            self._update_download_task(task_id, state="completed", progress=100,
                                       details="Сборка установлена и готова к запуску.", speed_label="")
        self._modpack_task_id = ""
        self._reset_modpack_controls()
        if self._pending_modpack_download:
            Path(self._pending_modpack_download).unlink(missing_ok=True)
            self._pending_modpack_download = ""
        self._refresh_profiles()
        self._refresh_profile_setup_controls()
        self._refresh_installed_versions()
        if profile_id == self.active_profile_id:
            self._refresh_mod_list()
        self.mod_status_label.setText(f"Сборка «{metadata['name']}» готова к запуску.")
        self._notify("Сборка установлена",
                     f"{metadata['name']} · Minecraft {metadata['minecraft_version']} · {metadata['loader']}",
                     "success", 6500)

    def _modpack_import_failed(self, message: str):
        if self._modpack_task_id:
            self._update_download_task(self._modpack_task_id, state="failed", details=str(message)[:260], speed_label="")
        self._modpack_task_id = ""
        self._reset_modpack_controls()
        if self._pending_modpack_download:
            Path(self._pending_modpack_download).unlink(missing_ok=True)
            self._pending_modpack_download = ""
        self.mod_status_label.setText(message)
        self._notify("Импорт сборки не завершён", message, "error", 8500)

    def _modpack_import_cancelled(self):
        if self._modpack_task_id:
            self._update_download_task(self._modpack_task_id, state="cancelled", details="Импорт сборки остановлен.", speed_label="")
        self._modpack_task_id = ""
        self._reset_modpack_controls()
        if self._pending_modpack_download:
            Path(self._pending_modpack_download).unlink(missing_ok=True)
            self._pending_modpack_download = ""
        self.mod_status_label.setText(
            "Импорт остановлен. Уже существующие файлы сборки не удалялись автоматически."
        )
        self._set_status("импорт сборки остановлен")
        self._notify("Импорт остановлен", "Сборка не отмечена как полностью установленная.", "info")
