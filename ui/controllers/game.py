from __future__ import annotations


import hashlib
import logging
import os
import re
import subprocess
import sys
import uuid
import psutil
from pathlib import Path

import minecraft_launcher_lib as mll
from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import (
    QPushButton, QFileDialog,
)

from core.minecraft_service import (VersionListWorker, InstallMinecraftWorker, LaunchWorker)
from utils.path_utils import resolve_launcher_root
from utils.version_metadata import read_version_metadata
from core.minecraft_process import is_minecraft_client_process
from core.download_control import DownloadTaskControl
from core.fiercy_pack import PACK_ID

log = logging.getLogger("fiercy.ui")



class GameMixin:
    """Логика раздела «game» (вынесена из прежнего монолитного LauncherWindow)."""

    # -------------------------- Minecraft versions/install/launch --------------------------
    def load_versions(self):
        if self.version_worker and self.version_worker.isRunning():
            return
        self.refresh_versions_button.setEnabled(False)
        self.install_status.setText("Загружаем официальный список версий Minecraft…")
        self._set_status("загрузка версий")
        self.version_worker = VersionListWorker()
        self.version_worker.loaded.connect(self._versions_loaded)
        self.version_worker.failed.connect(self._versions_failed)
        self.version_worker.start()

    def _versions_loaded(self, versions: list):
        self.refresh_versions_button.setEnabled(True)
        self.versions = versions
        self._populate_version_combo()
        hidden_snapshots = not self.show_snapshots_check.isChecked()
        suffix = " Снапшоты скрыты — включи их в настройках." if hidden_snapshots else ""
        self.install_status.setText(
            f"Доступно версий Minecraft: {self.version_combo.count()}.{suffix}"
        )
        self._set_status("список версий загружен")
        if self._has_active_profile():
            self._refresh_profile_setup_controls()
            if self.stack.currentIndex() == 1 and hasattr(self, "profile_workspace") and self.profile_workspace.currentIndex() == 0:
                self.search_mods()

    @staticmethod
    def _version_display_name(item: dict) -> str:
        version_id = str(item.get("id", "")).strip()
        labels = {
            "release": "Релиз",
            "snapshot": "Снапшот",
            "old_beta": "Старая Beta",
            "old_alpha": "Старая Alpha",
        }
        kind = labels.get(str(item.get("type", "")).lower(), "Версия")
        return f"{version_id}  ·  {kind}" if version_id else ""

    def _visible_minecraft_versions(self) -> list[dict]:
        show_snapshots = bool(
            self.show_snapshots_check.isChecked()
            if hasattr(self, "show_snapshots_check")
            else self.settings.value("versions/show_snapshots", False, type=bool)
        )
        return [
            item for item in self.versions
            if show_snapshots or str(item.get("type", "")).lower() != "snapshot"
        ]

    def _populate_version_combo(self):
        visible_versions = self._visible_minecraft_versions()
        previous = str(self.version_combo.currentData() or "")
        self.version_combo.blockSignals(True)
        self.version_combo.clear()
        for item in visible_versions:
            version_id = str(item.get("id", ""))
            if version_id:
                self.version_combo.addItem(self._version_display_name(item), version_id)
        preferred = previous or str(self.remote_versions_config.get("recommended_minecraft_version", ""))
        if not preferred:
            preferred = str(self.remote_launcher_config.get("recommended_minecraft_version", ""))
        index = self.version_combo.findData(preferred)
        if index < 0:
            release = next((item for item in visible_versions
                            if str(item.get("type", "")).lower() == "release"), None)
            fallback = str(release.get("id", "")) if release else (
                str(visible_versions[0].get("id", "")) if visible_versions else "")
            index = self.version_combo.findData(fallback)
        if index >= 0:
            self.version_combo.setCurrentIndex(index)
        elif not self.version_combo.count():
            self.version_combo.addItem("Нет доступных версий", None)
        self.version_combo.blockSignals(False)

        if hasattr(self, "profile_setup_version_combo"):
            profile_previous = str(self.profile_setup_version_combo.currentData() or "")
            self.profile_setup_version_combo.blockSignals(True)
            self.profile_setup_version_combo.clear()
            for item in visible_versions:
                version_id = str(item.get("id", ""))
                if version_id:
                    self.profile_setup_version_combo.addItem(self._version_display_name(item), version_id)
            profile = self._active_profile()
            preferred_profile = str(profile.get("minecraft_version", "") or profile_previous or "")
            profile_pos = self.profile_setup_version_combo.findData(preferred_profile)
            if profile_pos < 0:
                release = next((item for item in visible_versions
                                if str(item.get("type", "")).lower() == "release"), None)
                fallback = str(release.get("id", "")) if release else (
                    str(visible_versions[0].get("id", "")) if visible_versions else "")
                profile_pos = self.profile_setup_version_combo.findData(fallback)
            if profile_pos >= 0:
                self.profile_setup_version_combo.setCurrentIndex(profile_pos)
            elif not self.profile_setup_version_combo.count():
                self.profile_setup_version_combo.addItem("Нет доступных версий", None)
            self.profile_setup_version_combo.blockSignals(False)

    def _version_snapshot_setting_changed(self, checked: bool):
        if not getattr(self, "_settings_tracking_ready", False):
            # The setting widget is created before tracking is connected.
            pass
        if self.versions:
            self._populate_version_combo()
            total = self.version_combo.count()
            if checked:
                self.install_status.setText(f"Доступно версий Minecraft: {total}, включая снапшоты.")
            else:
                self.install_status.setText(f"Доступно стабильных и старых версий: {total}. Снапшоты скрыты.")
            if self._has_active_profile():
                self._refresh_profile_setup_controls()
        self._settings_changed()

    def _versions_failed(self, message: str):
        self.refresh_versions_button.setEnabled(True)
        self.install_status.setText(message)
        self._set_status("ошибка сети")
        self._notify("Не удалось загрузить версии", message, "error", 6500)

    def _active_profile(self) -> dict:
        return self.profile_manager.get(self.active_profile_id) or {}

    def _has_active_profile(self) -> bool:
        return bool(self.active_profile_id and self.profile_manager.get(self.active_profile_id))

    def _instance_dir(self) -> Path:
        if not self._has_active_profile():
            return self.game_root / "instances" / ".no-profile-selected"
        return self.profile_manager.instance_dir(self.active_profile_id)

    def _profile_game_root(self) -> Path:
        profile = self._active_profile()
        if not profile or str(profile.get("storage_root", "shared")) == "shared":
            return self.game_root
        legacy = self._instance_dir()
        versions = legacy / "versions"
        if versions.is_dir() and any(
                (folder / f"{folder.name}.json").is_file() for folder in versions.iterdir() if folder.is_dir()):
            return legacy
        try:
            self.profile_manager.update(self.active_profile_id, storage_root="shared")
        except Exception:
            log.exception("Не удалось обновить storage_root профиля")
        return self.game_root

    def _profile_game_root_for(self, profile: dict) -> Path:
        if str(profile.get("storage_root", "shared")) == "shared":
            return self.game_root
        legacy = self.profile_manager.instance_dir(str(profile.get("id", "")))
        versions = legacy / "versions"
        if versions.is_dir():
            try:
                if any((folder / f"{folder.name}.json").is_file()
                       for folder in versions.iterdir() if folder.is_dir()):
                    return legacy
            except OSError:
                pass
        return self.game_root

    def _refresh_installed_versions(self):
        """Главный экран показывает версии из обычной общей папки Minecraft."""
        if not hasattr(self, "installed_combo"):
            return
        previous = self.installed_combo.currentData()
        self.installed_combo.blockSignals(True)
        self.installed_combo.clear()
        try:
            items = mll.utils.get_installed_versions(str(self.game_root))
        except Exception:
            items = []
            versions_path = self.game_root / "versions"
            if versions_path.is_dir():
                for folder in versions_path.iterdir():
                    if (folder / f"{folder.name}.json").is_file():
                        items.append({"id": folder.name})
        for item in items:
            version_id = item.get("id") if isinstance(item, dict) else str(item)
            if not version_id:
                continue
            try:
                metadata = read_version_metadata(self.game_root, str(version_id))
                if metadata.get("loader") != "vanilla":
                    continue
            except (OSError, ValueError, KeyError, TypeError):
                continue
            label = f"Minecraft {version_id}"
            self.installed_combo.addItem(label, {"kind": "vanilla", "version_id": str(version_id)})
        for profile in self.profile_manager.all():
            version_id = str(profile.get("installed_version_id", "")).strip()
            if not version_id:
                continue
            try:
                metadata = read_version_metadata(self._profile_game_root_for(profile), version_id)
                # A profile entry is shown only if its installed version metadata exists.
                if not metadata:
                    continue
            except (OSError, ValueError, KeyError, TypeError):
                continue
            self.installed_combo.addItem(str(profile.get("name") or "Моя сборка"),
                                         {"kind": "profile", "profile_id": str(profile["id"])})
        pos = -1
        for i in range(self.installed_combo.count()):
            data = self.installed_combo.itemData(i)
            if data == previous:
                pos = i
                break
        if pos >= 0:
            self.installed_combo.setCurrentIndex(pos)
        if not self.installed_combo.count():
            self.installed_combo.addItem("Пока ничего не установлено", None)
        self.installed_combo.blockSignals(False)

    def _installed_version_changed(self, index: int):
        # Список обычной игры не изменяет выбранный профиль сборки.
        return

    def _start_install(self, minecraft_version: str, loader: str, loader_version: str,
                       profile_id: str = "", instance_dir: Path | None = None):
        if self.install_worker and self.install_worker.isRunning():
            return
        java_path = self.java_edit.text().strip() if hasattr(self, "java_edit") else str(
            self.settings.value("game/java_path", ""))
        auto_java = self.auto_java_check.isChecked() if hasattr(self, "auto_java_check") else self.settings.value(
            "game/auto_java", True, type=bool)
        self.install_button.setEnabled(False)
        if hasattr(self, "install_profile_button"):
            self.install_profile_button.setEnabled(False)
        self.install_progress.setValue(0)
        self.install_progress.show()
        self.install_status.setText("Подготовка к установке…")
        self._set_status("установка Minecraft")
        self._install_profile_id = profile_id
        profile = self.profile_manager.get(profile_id) if profile_id else {"name": "Обычный Minecraft"}
        target_instance = instance_dir or self.game_root
        install_control = DownloadTaskControl()
        self._install_task_id = "minecraft-" + uuid.uuid4().hex
        self.install_worker = InstallMinecraftWorker(
            profile or {}, str(self.game_root), str(target_instance), str(minecraft_version),
            loader or "vanilla", loader_version or "", java_path, auto_java,
            download_control=install_control, rate_limiter=self.download_rate_limiter,
        )
        task_title = (f"Minecraft {minecraft_version}" if (loader or "vanilla") == "vanilla"
                      else f"Minecraft {minecraft_version} + {(loader or '').title()}")
        self._register_download_task(
            self._install_task_id, task_title,
            f"Установка в профиль: {(profile or {}).get('name', 'Обычная игра')}",
            control=install_control, worker=self.install_worker, state="downloading",
        )
        self.install_worker.progress.connect(self._install_progress)
        self.install_worker.completed.connect(self._install_completed)
        self.install_worker.failed.connect(self._install_failed)
        self.install_worker.cancelled.connect(self._install_cancelled)
        self.cancel_install_button.setVisible(not bool(profile_id))
        self.cancel_profile_install_button.setVisible(bool(profile_id))
        self.cancel_install_button.setEnabled(True)
        self.cancel_profile_install_button.setEnabled(True)
        self.install_worker.start()

    def cancel_install(self):
        worker = self.install_worker
        if worker is None or not worker.isRunning():
            return
        worker.cancel()
        self.cancel_install_button.setEnabled(False)
        self.cancel_profile_install_button.setEnabled(False)
        self.cancel_install_button.setText("Остановка…")
        self.cancel_profile_install_button.setText("Остановка…")
        self.install_status.setText("Останавливаем загрузку и завершаем текущую сетевую операцию…")
        if self._install_profile_id and hasattr(self, "profile_setup_status"):
            self.profile_setup_status.setText("Останавливаем установку сборки…")
        self._set_status("отмена загрузки")

    def _reset_install_controls(self):
        enabled = not (self.maintenance_mode or self.minimum_version_block)
        self.install_button.setEnabled(enabled)
        if hasattr(self, "install_profile_button"):
            self.install_profile_button.setEnabled(self._has_active_profile() and enabled)
        for button in (self.cancel_install_button, self.cancel_profile_install_button):
            button.hide()
            button.setEnabled(True)
            button.setText("Отменить загрузку")

    def install_selected(self):
        """Ставит чистую Vanilla-версию в обычный каталог игры, без профиля."""
        if self.maintenance_mode or self.minimum_version_block:
            self._notify("Установка временно недоступна", self._policy_message(), "warning", 6500)
            return
        version = self.version_combo.currentData()
        if not version:
            self._notify("Список версий загружается",
                         "Подожди завершения загрузки списка Minecraft и повтори установку.", "info")
            return
        self._start_install(str(version), "vanilla", "", profile_id="", instance_dir=self.game_root)

    def install_profile(self):
        if self.maintenance_mode or self.minimum_version_block:
            self._notify("Установка временно недоступна", self._policy_message(), "warning", 6500)
            return
        if not self._has_active_profile():
            self._notify("Сборка не выбрана", "Сначала создай или выбери профиль.", "info")
            return
        if self.install_worker and self.install_worker.isRunning():
            return
        self.save_profile_setup(show_notice=False)
        profile = self._active_profile()
        version = str(profile.get("minecraft_version", "")).strip()
        if not version:
            self._notify("Не выбрана версия Minecraft", "Выбери Minecraft в параметрах сборки.", "warning")
            return
        self._start_install(version, str(profile.get("loader", "vanilla")),
                            str(profile.get("loader_version", "")), self.active_profile_id,
                            self._instance_dir())

    def _install_progress(self, percent: int, status: str):
        if percent >= 0:
            self.install_progress.setValue(percent)
        if self._install_task_id:
            self._parse_download_progress(self._install_task_id, status, percent)
        self.install_status.setText(status)
        if hasattr(self, "profile_setup_status") and self._install_profile_id:
            self.profile_setup_status.setText(status)
        self._set_status(status)

    def _install_completed(self, result: dict):
        if self._install_task_id:
            self._update_download_task(self._install_task_id, state="completed", progress=100,
                                       details=f"Установлено: {result.get('installed_version_id', '')}", speed_label="")
        self._install_task_id = ""
        self._reset_install_controls()
        self.install_progress.setValue(100)
        self.install_status.setText(f"Готово: {result['installed_version_id']}")
        profile_id = self._install_profile_id
        self._install_profile_id = None
        if profile_id and self.profile_manager.get(profile_id):
            self.profile_manager.update(
                profile_id,
                minecraft_version=result["minecraft_version"], loader=result["loader"],
                loader_version=result["loader_version"], installed_version_id=result["installed_version_id"],
                storage_root="shared",
            )
            if hasattr(self, "profile_setup_status") and profile_id == self.active_profile_id:
                self.profile_setup_status.setText(f"Сборка установлена: {result['installed_version_id']}")
        self._refresh_profiles()
        self._refresh_installed_versions()
        if profile_id == self.active_profile_id:
            self._refresh_mod_list()
        log.info("Установка завершена; profile=%s result=%s", profile_id or "обычная игра", result)
        self._set_status("установка завершена")

    def _install_failed(self, message: str):
        if self._install_task_id:
            self._update_download_task(self._install_task_id, state="failed", details=str(message)[:260], speed_label="")
        self._install_task_id = ""
        self._reset_install_controls()
        self.install_status.setText("Установка не завершена. Подробности в логах.")
        if hasattr(self, "profile_setup_status") and self._install_profile_id:
            self.profile_setup_status.setText("Установка не завершена. Подробности в логах.")
        self._install_profile_id = None
        self._set_status("ошибка установки")
        self._notify("Не удалось установить Minecraft", message, "error", 8000)

    def _install_cancelled(self):
        if self._install_task_id:
            self._update_download_task(self._install_task_id, state="cancelled", details="Загрузка остановлена пользователем.", speed_label="")
        self._install_task_id = ""
        profile_id = self._install_profile_id
        self._install_profile_id = None
        self._reset_install_controls()
        self.install_progress.setValue(0)
        self.install_status.setText("Загрузка остановлена. Можно безопасно начать установку заново.")
        if hasattr(self, "profile_setup_status") and profile_id:
            self.profile_setup_status.setText("Установка остановлена пользователем. Сборка не отмечена как установленная.")
        self._set_status("загрузка остановлена")
        self._notify("Загрузка остановлена", "Незавершённый сетевой файл не будет принят как установленный.", "info")

    def _build_launch_account(self) -> dict | None:
        nickname = self.nickname_edit.text().strip() if hasattr(self, "nickname_edit") else ""
        if not re.fullmatch(r"[A-Za-z0-9_]{3,16}", nickname):
            self._notify("Проверь никнейм",
                         "Ник должен содержать 3–16 символов: только латинские буквы, цифры и подчёркивание.",
                         "warning")
            if hasattr(self, "nickname_edit"):
                self.nickname_edit.setFocus()
            return None
        md5 = hashlib.md5(f"OfflinePlayer:{nickname}".encode("utf-8")).digest()
        offline_uuid = str(uuid.UUID(bytes=md5, version=3)).replace("-", "")
        account = {"name": nickname, "id": offline_uuid, "access_token": "0", "user_type": "legacy"}
        self.settings.setValue("profile/nickname", nickname)
        self.settings.sync()
        return account

    def launch_selected(self):
        if self._ensure_no_minecraft_running():
            return
        if self.maintenance_mode or self.minimum_version_block:
            self._notify("Запуск временно недоступен", self._policy_message(), "warning", 6500)
            return
        selection = self.installed_combo.currentData()
        if not selection:
            self._notify("Пока нечего запускать", "Сначала установи обычный Minecraft или свою сборку.", "warning")
            return
        account = self._build_launch_account()
        if not account:
            return
        if isinstance(selection, dict) and selection.get("kind") == "profile":
            profile_id = str(selection.get("profile_id", ""))
            profile = self.profile_manager.get(profile_id)
            if not profile:
                self._refresh_installed_versions()
                self._notify("Сборка не найдена", "Обнови список установленных версий и выбери сборку ещё раз.", "warning")
                return
            version_id = str(profile.get("installed_version_id", "")).strip()
            if not version_id:
                self._notify("Сборка ещё не установлена", "Открой «Моды и сборки» → «Мои сборки» и установи её.", "warning")
                return
            if str(profile.get("kind", "")) == PACK_ID:
                self._launch_fiercyzombi_profile(profile, account, self.play_button)
                return
            self._start_launch(version_id, self._profile_game_root_for(profile),
                               self.profile_manager.instance_dir(profile_id), account, self.play_button)
        else:
            version_id = str(selection.get("version_id", "")) if isinstance(selection, dict) else str(selection)
            self._start_launch(version_id, self.game_root, self.game_root, account, self.play_button)

    def launch_active_profile(self):
        if self._ensure_no_minecraft_running():
            return
        if self.maintenance_mode or self.minimum_version_block:
            self._notify("Запуск временно недоступен", self._policy_message(), "warning", 6500)
            return
        if not self._has_active_profile():
            self._notify("Сборка не выбрана", "Сначала создай или выбери профиль.", "info")
            return
        self.save_profile_setup(show_notice=False)
        profile = self._active_profile()
        version_id = str(profile.get("installed_version_id", "")).strip()
        if not version_id:
            self._notify("Сборка ещё не установлена", "Нажми «Установить / проверить сборку».", "warning")
            return
        account = self._build_launch_account()
        if account:
            if str(profile.get("kind", "")) == PACK_ID:
                self._launch_fiercyzombi_profile(profile, account, self.play_profile_button)
                return
            self._start_launch(version_id, self._profile_game_root(), self._instance_dir(), account,
                               self.play_profile_button)

    def _start_launch(self, version_id: str, game_root: Path, instance_dir: Path,
                      account: dict, button: QPushButton):
        if self._ensure_no_minecraft_running():
            return
        ram = self.ram_slider.value() if hasattr(self, "ram_slider") else int(self.settings.value("game/ram", 4))
        java_path = self.java_edit.text().strip() if hasattr(self, "java_edit") else str(
            self.settings.value("game/java_path", ""))
        auto_java = self.auto_java_check.isChecked() if hasattr(self, "auto_java_check") else self.settings.value(
            "game/auto_java", True, type=bool)
        jvm_arguments = self.jvm_edit.text().strip() if hasattr(self, "jvm_edit") else str(
            self.settings.value("game/jvm_arguments", ""))
        button.setEnabled(False)
        import time
        self._game_diagnostic_instance_dir = Path(instance_dir).expanduser().resolve()
        self._game_console_log_path = self._game_diagnostic_instance_dir / "logs" / "fiercy-console-latest.log"
        self._game_launch_started_at = time.time()
        self._game_process_started_at = 0.0
        self._game_diagnostic_pending_pid = 0
        self._game_process_handle = None
        self._last_minecraft_diagnostic = {}
        if hasattr(self, "diagnostic_status_label"):
            self.diagnostic_status_label.setText("Minecraft запускается. При аварийном завершении лаунчер соберёт свежие логи и разберёт ошибку.")
        if hasattr(self, "diagnostic_view"):
            self.diagnostic_view.clear()
        self._launch_button_in_use = button
        self._set_status("запуск Minecraft")
        self.launch_worker = LaunchWorker(
            str(game_root), str(instance_dir), str(version_id), account, ram,
            java_path, auto_java, jvm_arguments,
        )
        self.launch_worker.progress.connect(self._set_status)
        self.launch_worker.game_process_started.connect(self._minecraft_game_process_started)
        self.launch_worker.started_game.connect(self._game_started)
        self.launch_worker.failed.connect(self._launch_failed)
        self.launch_worker.start()

    def _minecraft_game_process_started(self, pid: int) -> None:
        try:
            process = psutil.Process(int(pid))
            self._game_process_pid = int(pid)
            self._game_process_create_time = process.create_time()
        except (psutil.Error, OSError, ValueError, TypeError):
            self._game_process_pid = int(pid)
            self._game_process_create_time = None
        self._minecraft_running_pids.add(int(pid))
        self._minecraft_running = True
        self._game_diagnostic_pending_pid = int(pid)
        self._game_process_started_at = __import__("time").time()
        worker = getattr(self, "launch_worker", None)
        if worker is not None:
            self._game_console_log_path = Path(getattr(worker, "console_log_path", self._game_console_log_path))
            self._game_process_handle = getattr(worker, "process_handle", None)
        self._refresh_play_buttons()
        log.info("Minecraft process tracked by launcher: pid=%s", pid)

    def _refresh_minecraft_process_state(self) -> None:
        """Poll Windows Java processes so games launched from any page are exclusive."""
        running: set[int] = set()
        try:
            for process in psutil.process_iter(attrs=["pid", "name", "cmdline"]):
                try:
                    info = process.info or {}
                    pid = int(info.get("pid") or 0)
                    if pid and is_minecraft_client_process(info.get("name", ""), info.get("cmdline")):
                        running.add(pid)
                except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess, OSError, ValueError):
                    continue
        except (psutil.Error, OSError):
            log.debug("Unable to enumerate processes while checking Minecraft state", exc_info=True)

        tracked_pid = int(self._game_process_pid or 0)
        tracked_process_exited = False
        if tracked_pid:
            try:
                tracked = psutil.Process(tracked_pid)
                alive = tracked.is_running() and tracked.status() != psutil.STATUS_ZOMBIE
                create_time = tracked.create_time() if alive else None
                if alive and (self._game_process_create_time is None or
                              abs(create_time - self._game_process_create_time) < 0.02):
                    running.add(tracked_pid)
                else:
                    self._game_process_pid = 0
                    self._game_process_create_time = None
                    tracked_process_exited = True
            except (psutil.NoSuchProcess, psutil.ZombieProcess):
                self._game_process_pid = 0
                self._game_process_create_time = None
                tracked_process_exited = True
            except (psutil.AccessDenied, OSError):
                # Prefer a temporary false-positive to allowing a duplicate client.
                if self._game_process_create_time is not None:
                    running.add(tracked_pid)

        previous = bool(self._minecraft_running)
        self._minecraft_running_pids = running
        self._minecraft_running = bool(running)
        if self._minecraft_running != previous:
            if self._minecraft_running:
                log.info("Minecraft client detected; duplicate launch is disabled (pid=%s)", sorted(running))
            else:
                log.info("All tracked Minecraft client processes have exited")
        self._refresh_play_buttons()
        if tracked_process_exited or (previous and not self._minecraft_running):
            self._handle_minecraft_process_exit()

    def _refresh_play_buttons(self) -> None:
        if not hasattr(self, "play_button"):
            return
        game_running = bool(self._minecraft_running)
        worker_running = bool(self.launch_worker and self.launch_worker.isRunning())
        pack_busy = bool(self.fiercyzombi_worker and self.fiercyzombi_worker.isRunning())
        launch_pending = worker_running or bool(self._launch_button_in_use) or bool(
            pack_busy and self._fiercyzombi_launch_after_sync
        )
        blocked = bool(self.maintenance_mode or self.minimum_version_block)
        selection = self.installed_combo.currentData() if hasattr(self, "installed_combo") else None
        selected_ready = bool(selection)
        if isinstance(selection, dict) and selection.get("kind") == "profile":
            selected_profile = self.profile_manager.get(str(selection.get("profile_id", "")))
            selected_ready = bool(selected_profile and selected_profile.get("installed_version_id"))

        def update(button, normal_text, *, ready=True):
            if button is None:
                return
            if game_running:
                button.setText("ЗАПУЩЕНО")
                button.setEnabled(False)
            elif launch_pending:
                button.setText("ЗАПУСК…")
                button.setEnabled(False)
            else:
                button.setText(normal_text)
                button.setEnabled(bool(ready) and not blocked and not pack_busy)

        update(getattr(self, "play_button", None), "ИГРАТЬ", ready=selected_ready)
        active = self._active_profile() if self._has_active_profile() else {}
        profile_ready = bool(active and active.get("installed_version_id"))
        update(getattr(self, "play_profile_button", None), "Играть", ready=profile_ready)
        pack_profile = self._fiercyzombi_profile()
        pack_ready = bool(pack_profile and pack_profile.get("installed_version_id"))
        update(getattr(self, "fiercyzombi_play_button", None), "Играть", ready=pack_ready)

    def _ensure_no_minecraft_running(self) -> bool:
        self._refresh_minecraft_process_state()
        if self._minecraft_running:
            self._notify(
                "Minecraft уже запущен",
                "Закрой текущее окно Minecraft, прежде чем запускать другую версию или сборку.",
                "warning", 6500,
            )
            return True
        if self.launch_worker and self.launch_worker.isRunning():
            self._notify("Minecraft запускается", "Дождись завершения текущего запуска.", "info")
            return True
        if self.fiercyzombi_worker and self.fiercyzombi_worker.isRunning() and self._fiercyzombi_launch_after_sync:
            self._notify("Подготавливается запуск FiercyZombi", "Дождись проверки файлов сборки.", "info")
            return True
        return False

    def _game_started(self, message: str):
        self._launch_button_in_use = None
        self._set_status("Minecraft запущен")
        self.install_status.setText(message)
        log.info(message)
        self._refresh_minecraft_process_state()

    def _launch_failed(self, message: str):
        self._launch_button_in_use = None
        self._game_process_pid = 0
        self._game_process_create_time = None
        self._set_status("ошибка запуска")
        self._notify("Не удалось запустить Minecraft", message, "error", 8000)
        self._refresh_minecraft_process_state()
        self.run_minecraft_diagnostics(automatic=True, launch_error=message)

    def _handle_minecraft_process_exit(self):
        pid = int(getattr(self, "_game_diagnostic_pending_pid", 0) or 0)
        if not pid:
            return
        self._game_diagnostic_pending_pid = 0
        process_handle = getattr(self, "_game_process_handle", None)
        try:
            exit_code = process_handle.poll() if process_handle is not None else None
        except (OSError, ValueError):
            exit_code = None
        if exit_code == 0:
            if hasattr(self, "diagnostic_status_label"):
                self.diagnostic_status_label.setText("Minecraft завершил работу штатно. Код выхода: 0. Признаков аварийного завершения нет.")
            return
        QTimer.singleShot(450, lambda: self.run_minecraft_diagnostics(automatic=True))

    # -------------------------- Settings --------------------------
    def _browse_game_dir(self):
        path = QFileDialog.getExistingDirectory(self, "Выбери место, где создать FiercyLauncher",
                                                self.game_dir_edit.text())
        if path:
            self.game_dir_edit.setText(path)
            try:
                target = resolve_launcher_root(path)
                self.resolved_root_label.setText(f"Будет использоваться: {target}")
            except ValueError:
                self.resolved_root_label.setText("Выбери корректную папку.")

    def _browse_java(self):
        path, _ = QFileDialog.getOpenFileName(self, "Выбери Java executable", "",
                                              "Java executable (java.exe javaw.exe);;All files (*.*)")
        if path:
            self.java_edit.setText(path)

    def _install_launcher_copy_if_needed(self, target_root: Path) -> bool:
        if not getattr(sys, "frozen", False):
            return False
        source = Path(sys.executable).resolve().parent
        target = target_root.resolve()
        if source == target:
            return False
        executable_name = Path(sys.executable).name
        target_executable = target / executable_name
        if not target_executable.is_file():
            raise FileNotFoundError(f"После переноса не найден {target_executable}")
        subprocess.Popen([str(target_executable), "--installed-copy"], cwd=str(target),
                         close_fds=(os.name != "nt"))
        self._allow_update_close = True
        QTimer.singleShot(300, self.close)
        self._notify("FiercyLauncher перенесён",
                     f"Файлы приложения и игровые данные находятся в {target}. Запускается новая копия.", "success",
                     3000)
        return True

    def _storage_migration_progress(self, message: str):
        self.settings_dirty_label.setText(message)
        self._set_status(message)

    def _storage_migration_failed(self, message: str):
        self.save_settings_button.setEnabled(True)
        self.settings_dirty_label.setText("Перенос не завершён. Изменения не сохранены — можно повторить.")
        self._set_status("ошибка переноса папки")
        self._notify("Не удалось перенести FiercyLauncher", message, "error", 8500)

    def _storage_migration_completed(self, destination: str):
        self.save_settings_button.setEnabled(True)
        self._commit_settings(Path(destination).resolve())
