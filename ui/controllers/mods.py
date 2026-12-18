from __future__ import annotations

from core.repository.curseforge import CurseForgeDetailsWorker, CurseForgeInstallWorker, CurseForgeSearchWorker
from core.repository.fiercy_site import SiteDetailsWorker, SiteInstallWorker, SiteSearchWorker
from core.repository.ftb import FTBDetailsWorker, FTBInstallWorker, FTBSearchWorker
from core.repository.registry import SOURCES, source_of

import json

import logging
import os
import re
import uuid
from pathlib import Path

from PyQt5.QtCore import Qt, QTimer, QObject, pyqtSignal
from PyQt5.QtWidgets import (
    QWidget, QLabel, QPushButton, QHBoxLayout, QFileDialog, QListWidgetItem, QMenu,
    QMessageBox,
)

from utils.logging_setup import user_data_dir
from core.mod_service import (list_mod_files, set_mod_enabled, add_local_mods,
                         ModrinthSearchWorker, ModrinthProjectDetailsWorker,
                         ModrinthImageWorker, ModrinthInstallWorker)
from ui.modrinth_ui import ModrinthProjectDetailsDialog
from widgets.switch import SwitchCheckBox
from utils.image_utils import strip_invalid_png_profiles
from core.download_control import DownloadTaskControl

log = logging.getLogger("fiercy.ui")



class ModInstallTaskRelay(QObject):
    """Переносит события QThread в GUI-поток вместе с ID задачи."""
    result = pyqtSignal(str, object, str)
    progress = pyqtSignal(str, str)
    warnings = pyqtSignal(str, object)
    finished = pyqtSignal(str)


class ModsMixin:
    """Логика раздела «mods» (вынесена из прежнего монолитного LauncherWindow)."""

    # -------------------------- Mods and imports --------------------------
    # ── Установленные моды (модель + делегат, без виджета на строку) ─────────
    def _filter_profile_mod_list(self, *_args):
        view = getattr(self, "profile_mod_list", None)
        if view is None:
            return
        query = self.profile_mod_search_edit.text() if hasattr(self, "profile_mod_search_edit") else ""
        mode = str(self.profile_mod_filter_combo.currentData() or "all") if hasattr(self, "profile_mod_filter_combo") else "all"
        visible = view.set_filter(query, mode)
        total = view.model_.total()
        if hasattr(self, "mods_empty"):
            self.mods_empty.setVisible(visible == 0)
            view.setVisible(visible > 0)
            if visible == 0 and total:
                self.mods_empty.set_text("Ничего не найдено", "Измени запрос или фильтр.")
            elif visible == 0:
                self.mods_empty.set_text("Модов пока нет", "Добавь .jar или установи из каталога.")
        if hasattr(self, "mod_count_label"):
            base = str(self.mod_count_label.property("baseText") or "")
            suffix = f" · показано {visible}/{total}" if (query or mode != "all") and base else ""
            self.mod_count_label.setText(base + suffix)

    def _mods_signature(self, mods: list[dict]) -> tuple:
        return (str(self._instance_dir()), tuple((m["name"], int(m.get("size", 0)), bool(m["enabled"])) for m in mods))

    def _refresh_mod_list(self, force: bool = False):
        view = getattr(self, "profile_mod_list", None)
        if view is None:
            return
        if not self._has_active_profile():
            view.set_mods([])
            self._mods_sig = None
            self.mod_count_label.setProperty("baseText", "")
            self.mod_count_label.setText("Выбери сборку")
            self._filter_profile_mod_list()
            return
        try:
            mods = list_mod_files(self._instance_dir())
        except Exception as exc:
            self.mod_count_label.setText(f"Не удалось прочитать mods: {exc}")
            return
        signature = self._mods_signature(mods)
        if not force and signature == getattr(self, "_mods_sig", None):
            return  # ничего не изменилось — не перестраиваем список при переключении вкладок
        self._mods_sig = signature
        metadata = {}
        metadata_path = self._instance_dir() / ".fiercy" / "modrinth-installed.json"
        try:
            if metadata_path.is_file():
                loaded = json.loads(metadata_path.read_text(encoding="utf-8"))
                metadata = loaded if isinstance(loaded, dict) else {}
        except Exception:
            log.exception("Не удалось прочитать привязки установленных модов")
        view.set_mods(mods, metadata)
        self._mods_metadata = metadata
        enabled = sum(1 for item in mods if item["enabled"])
        instance = self._instance_dir()

        def count(sub: str) -> int:
            folder = instance / sub
            return sum(1 for _ in folder.iterdir()) if folder.is_dir() else 0

        summary = f"Модов: {len(mods)} (вкл. {enabled})  ·  ресурспаков: {count('resourcepacks')}  ·  шейдеров: {count('shaderpacks')}"
        self.mod_count_label.setProperty("baseText", summary)
        self.mod_count_label.setText(summary)
        self._filter_profile_mod_list()

    def _set_mod_enabled(self, filename: str, enabled: bool):
        if not self._has_active_profile():
            return
        try:
            set_mod_enabled(self._instance_dir(), filename, enabled)
        except Exception as exc:
            self._notify("Не удалось изменить мод", str(exc), "error")
        self._refresh_mod_list(force=True)

    def _open_installed_mod(self, filename: str):
        info = getattr(self, "_mods_metadata", {}).get(filename, {})
        if isinstance(info, dict) and info.get("project_id"):
            self.open_modrinth_project_details(dict(info))
        else:
            self._search_installed_mod(filename)

    def _show_installed_mod_menu(self, filename: str, global_pos):
        menu = QMenu(self)
        toggle = menu.addAction("Включить / выключить")
        details = menu.addAction("Найти в каталоге")
        menu.addSeparator()
        remove = menu.addAction("Удалить")
        chosen = menu.exec_(global_pos)
        if chosen is toggle:
            mod = self.profile_mod_list.current_mod() or {}
            self._set_mod_enabled(filename, not bool(mod.get("enabled")))
        elif chosen is details:
            self._open_installed_mod(filename)
        elif chosen is remove:
            self._remove_mod_file(filename)

    def _remove_mod_file(self, filename: str):
        folder = (self._instance_dir() / "mods").resolve()
        candidate = (folder / Path(filename).name).resolve()
        try:
            if candidate.parent != folder or not candidate.is_file():
                raise ValueError("Файл больше не находится в папке mods этой сборки.")
            candidate.unlink()
            self._notify("Мод удалён", candidate.name, "success")
        except Exception as exc:
            self._notify("Не удалось удалить мод", str(exc), "error")
        self._refresh_mod_list(force=True)

    def toggle_selected_mod(self):
        mod = self.profile_mod_list.current_mod()
        if not self._has_active_profile() or not mod:
            self._notify("Мод не выбран", "Выбери мод в списке.", "info")
            return
        self._set_mod_enabled(str(mod["name"]), not bool(mod.get("enabled")))

    def remove_selected_mod(self):
        mod = self.profile_mod_list.current_mod()
        if not self._has_active_profile() or not mod:
            self._notify("Мод не выбран", "Выбери мод в списке.", "info")
            return
        self._remove_mod_file(str(mod["name"]))







    def _search_installed_mod(self, name: str):
        self._switch_profile_workspace(0, search=False)
        self.mod_content_type_combo.setCurrentIndex(self.mod_content_type_combo.findData("mod"))
        self.mod_search_edit.setText(Path(name).stem)
        self.search_mods()





    def add_local_mod_files(self):
        if not self._has_active_profile():
            self._notify("Сборка не выбрана", "Сначала создай свою сборку или выбери одну из списка.", "info")
            return
        files, _ = QFileDialog.getOpenFileNames(self, "Добавить локальные JAR-моды", "", "Minecraft mods (*.jar)")
        if not files:
            return
        try:
            added = add_local_mods(self._instance_dir(), files)
            self._refresh_mod_list()
            self._notify("Моды добавлены", f"Добавлено файлов: {len(added)}", "success")
        except Exception as exc:
            self._notify("Не удалось добавить моды", str(exc), "error")

    def _open_profile_subfolder(self, name: str):
        if not self._has_active_profile():
            self._notify("Сборка не выбрана", "Сначала создай свою сборку или выбери одну из списка.", "info")
            return
        allowed = {"mods", "config", "resourcepacks", "shaderpacks", "saves", "screenshots"}
        if name not in allowed:
            return
        self._open_folder(self._instance_dir() / name)

    def _current_mod_compatibility(self) -> tuple[str, str]:
        profile = self._active_profile()
        return str(profile.get("minecraft_version", "")).strip(), str(profile.get("loader", "vanilla")).lower()

    def _catalog_target_profile(self) -> dict:
        return self.profile_manager.get(str(self.catalog_profile_id or "")) or {}

    def _has_catalog_target_profile(self) -> bool:
        return bool(self._catalog_target_profile())

    def _catalog_mod_compatibility(self) -> tuple[str, str]:
        profile = self._catalog_target_profile()
        return str(profile.get("minecraft_version", "")).strip(), str(profile.get("loader", "vanilla")).lower()

    def _catalog_profile_changed(self, index: int):
        if index < 0 or not hasattr(self, "catalog_profile_combo"):
            return
        selected = str(self.catalog_profile_combo.itemData(index) or "")
        if selected and not self.profile_manager.get(selected):
            selected = ""
        if selected == self.catalog_profile_id:
            return
        self.catalog_profile_id = selected
        if selected:
            profile = self.profile_manager.get(selected) or {}
            self.catalog_target_hint.setText(f"{profile.get('minecraft_version', '?')} · {str(profile.get('loader', 'vanilla')).title()}")
        else:
            self.catalog_target_hint.setText("Сборка не выбрана — доступны только готовые сборки.")
        self._refresh_catalog_project_states()
        if self.profile_workspace.currentIndex() == 0:
            self.search_mods()

    def _refresh_catalog_project_states(self):
        if not hasattr(self, "mod_catalog_widget"):
            return
        profile = self._catalog_target_profile()
        if not profile:
            self.mod_catalog_widget.set_project_states({})
            return
        installed = set()
        states: dict[str, tuple[str, str]] = {}
        persisted_project_id = str(profile.get("modpack_project_id", "")).strip()
        if persisted_project_id and profile.get("installed_version_id"):
            installed.add(persisted_project_id)
        # Восстанавливаем состояние очереди именно для выбранной сборки.
        # Задачи других профилей не должны менять подписи карточек этого каталога.
        for task_id, task in self._mod_install_tasks.items():
            if str(task.get("profile_id", "")) != str(profile.get("id", "")):
                continue
            project_id = str(task.get("project_id", ""))
            if project_id:
                state = "downloading" if task_id in self._mod_install_active else "queued"
                states[project_id] = (state, "Скачивание" if state == "downloading" else "В очереди")
        try:
            instance = self.profile_manager.instance_dir(str(profile["id"])).resolve()
            markers = (instance / ".fiercy" / "modpack-provider.json",
                       instance / ".fiercy" / "modrinth-modpack.json")
            for modpack_marker in markers:
                if modpack_marker.is_file():
                    try:
                        marker_data = json.loads(modpack_marker.read_text(encoding="utf-8"))
                        if isinstance(marker_data, dict) and marker_data.get("project_id") and profile.get("installed_version_id"):
                            installed.add(str(marker_data["project_id"]))
                    except (OSError, ValueError, UnicodeError):
                        log.warning("Не удалось прочитать запись сборки каталога: %s", modpack_marker)
            metadata_path = instance / ".fiercy" / "modrinth-installed.json"
            if metadata_path.is_file():
                metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
                raw_files = metadata.get("files", {}) if isinstance(metadata, dict) else {}
                if not isinstance(raw_files, dict):
                    raw_files = {}
                if not raw_files and isinstance(metadata, dict):
                    # Формат до schema 2: filename -> project data.
                    for filename, record in metadata.items():
                        if filename == "schema" or not isinstance(record, dict):
                            continue
                        folder = {"mod": "mods", "resourcepack": "resourcepacks", "shader": "shaderpacks"}.get(
                            str(record.get("project_type", "mod")), "mods")
                        raw_files[f"{folder}/{Path(str(filename)).name}"] = record
                for relative, record in raw_files.items():
                    if not isinstance(record, dict) or not record.get("project_id"):
                        continue
                    rel_path = Path(str(relative))
                    if rel_path.is_absolute() or ".." in rel_path.parts or not rel_path.parts:
                        continue
                    candidate = instance / rel_path
                    if candidate.is_symlink():
                        continue
                    if not candidate.exists() and candidate.suffix.lower() == ".jar":
                        disabled = candidate.with_name(candidate.name + ".disabled")
                        if disabled.exists() and not disabled.is_symlink():
                            candidate = disabled
                    resolved = candidate.resolve()
                    if instance in resolved.parents and resolved.is_file():
                        installed.add(str(record["project_id"]))
        except Exception:
            log.exception("Не удалось проверить установленные проекты Modrinth")
        for card in self.mod_catalog_widget.cards:
            project_id = str(card.project.get("project_id", ""))
            if project_id in installed:
                states[project_id] = ("installed", "Уже в сборке")
        self.mod_catalog_widget.set_project_states(states)

    def _profile_content_tab_changed(self, index: int):
        # Внутренняя вкладка содержит только файлы выбранной сборки.
        self._refresh_mod_list()

    def _resize_profile_catalog(self):
        if hasattr(self, "mod_catalog_widget"):
            self.mod_catalog_widget.updateGeometry()
            self.mod_catalog_widget.scroll.updateGeometry()
            self.mod_catalog_widget._reflow()

    def _select_mod_content_type(self, project_type: str):
        index = self.mod_content_type_combo.findData(project_type)
        if index >= 0 and index != self.mod_content_type_combo.currentIndex():
            self.mod_content_type_combo.setCurrentIndex(index)
        elif index >= 0:
            self._catalog_filters_changed()

    def _catalog_source(self) -> str:
        return str(getattr(self, "catalog_source", "modrinth"))

    def _catalog_search_request_key(self) -> tuple:
        """Ключ запроса должен одинаково формироваться при запуске и при получении ответа."""
        return (
            self._catalog_source(),
            self.mod_search_edit.text().strip().casefold(),
            str(self.mod_content_type_combo.currentData() or "modpack"),
            str(self.mod_sort_combo.currentData() or "downloads"),
            *(self._catalog_mod_compatibility() if self._has_catalog_target_profile() else ("", "")),
        )

    def _catalog_source_changed(self, index: int) -> None:
        self.catalog_source = ("modrinth", "curseforge", "fiercy", "ftb")[max(0, min(3, int(index)))]
        self.settings.setValue("catalog/source", self.catalog_source)
        self._mod_search_filter_key = None
        self.search_mods()

    def _catalog_filters_changed(self, *_args):
        if hasattr(self, "mod_type_buttons"):
            active = str(self.mod_content_type_combo.currentData() or "modpack")
            for key, button in self.mod_type_buttons.items():
                button.setChecked(key == active)
        if self.profile_workspace.currentIndex() == 0:
            self.search_mods()

    def search_mods(self, *_args, load_more: bool = False):
        if not hasattr(self, "mod_catalog_widget"):
            return
        if self.profile_workspace.currentIndex() != 0:
            return
        source = self._catalog_source()
        if source == "fiercy":
            self.mod_catalog_widget.show_development_notice("Fiercy")
            self.mod_status_label.setText("Собственный каталог Fiercy находится в разработке.")
            return
        if source == "ftb" and str(self.mod_content_type_combo.currentData() or "modpack") != "modpack":
            self.mod_catalog_widget.clear("FTB содержит готовые сборки. Выбери тип «Сборки», чтобы просматривать каталог Feed The Beast.")
            self.mod_status_label.setText("Источник FTB предназначен для готовых сборок Minecraft.")
            return
        project_type = str(self.mod_content_type_combo.currentData() or "modpack")
        if not self._has_catalog_target_profile() and project_type != "modpack":
            self.mod_catalog_widget.clear("Выбери сборку, чтобы увидеть совместимые моды, ресурспаки и шейдеры.")
            self.mod_status_label.setText("Готовые сборки можно смотреть и скачивать без выбранной сборки.")
            return
        if self.mod_search_worker and self.mod_search_worker.isRunning():
            # При изменении фильтра после окончания текущего запроса выполняем
            # новый поиск, а не теряем действие пользователя.
            self._mod_search_pending = not load_more
            return
        game_version, loader = self._catalog_mod_compatibility() if self._has_catalog_target_profile() else ("", "")
        if not game_version and project_type != "modpack":
            self.mod_catalog_widget.clear("Выбери сборку, чтобы увидеть совместимые проекты.")
            self.mod_status_label.setText("Готовые сборки доступны без выбранного профиля.")
            return

        ok, reason = SOURCES[source].available()
        if not ok:
            self.mod_catalog_widget.clear(reason)
            self.mod_status_label.setText(reason)
            return
        query = self.mod_search_edit.text().strip()
        sort = str(self.mod_sort_combo.currentData() or "downloads")
        filter_key = self._catalog_search_request_key()
        if load_more and filter_key != self._mod_search_filter_key:
            load_more = False
        if not load_more:
            self._mod_image_queue.clear()
            self._mod_search_offset = 0
            self._mod_search_total = 0
            self._mod_search_filter_key = filter_key
            self.mod_catalog_widget.clear("Загрузка…")
        elif self._mod_search_offset >= self._mod_search_total > 0:
            return

        offset = self._mod_search_offset if load_more else 0
        self.mod_catalog_widget.set_loading(True, "Загрузка…")
        compatibility_label = f"Minecraft {game_version}"
        if project_type == "mod" and loader and loader != "vanilla":
            compatibility_label += f" · совместимость загрузчика проверяется в версиях проекта ({loader})"
        self.mod_status_label.setText(f"{project_type.capitalize()} · {compatibility_label}")
        search_cls = {"modrinth": ModrinthSearchWorker, "curseforge": CurseForgeSearchWorker,
                      "fiercy": SiteSearchWorker, "ftb": FTBSearchWorker}[source]
        if source == "fiercy":
            worker = SiteSearchWorker(query, project_type, offset, 24, self)
        else:
            worker = search_cls(
                query, game_version, loader, project_type, sort, offset=offset, limit=24, parent=self,
            )
        worker.loaded.connect(
            lambda payload, append=load_more, key=filter_key: self._mod_search_loaded(payload, append, key)
        )
        worker.failed.connect(self._mod_operation_failed)
        worker.finished.connect(self._run_pending_mod_search)
        self._retain_worker(worker)
        self.mod_search_worker = worker
        worker.start()

    def _run_pending_mod_search(self):
        if getattr(self, "_mod_search_pending", False):
            self._mod_search_pending = False
            QTimer.singleShot(0, self.search_mods)

    def _mod_search_loaded(self, payload: dict, append: bool = False, request_key=None):
        current_key = self._catalog_search_request_key()
        if request_key is not None and request_key != current_key:
            self.mod_catalog_widget.set_loading(False)
            return

        results = list(payload.get("results", []) or [])
        total_hits = int(payload.get("total_hits", len(results)) or len(results))
        offset = int(payload.get("offset", 0) or 0)
        if not append:
            self.mod_catalog_widget.clear()
        if not results:
            if not append:
                self.mod_catalog_widget.set_empty(
                    "Совместимых проектов не найдено. Попробуй очистить поиск или выбрать другой тип контента."
                )
                self._mod_search_offset = 0
                self._mod_search_total = 0
            else:
                self.mod_catalog_widget.set_has_more(False)
                self.mod_catalog_widget.count_label.setText(
                    f"Показано {len(self.mod_catalog_widget.cards)} проектов. Больше результатов нет."
                )
            self.mod_status_label.setText("Попробуй очистить поиск или выбрать другой тип контента.")
            self.mod_catalog_widget.set_loading(False)
            return

        _game_version, active_loader = self._catalog_mod_compatibility() if self._has_catalog_target_profile() else ("", "vanilla")
        for result in results:
            result["requires_loader"] = (
                str(result.get("project_type", "mod")) == "mod" and active_loader == "vanilla"
            )
        cards = self.mod_catalog_widget.append_projects(results, total_hits)
        self._refresh_catalog_project_states()
        for result, card in zip(results, cards):
            icon_url = str(result.get("icon_url", ""))
            if icon_url:
                self._mod_image_queue.append((icon_url, card))
        self._start_next_mod_image_workers()

        self._mod_search_total = total_hits
        self._mod_search_offset = offset + len(results)
        self.mod_catalog_widget.set_loading(False)
        self.mod_catalog_widget.set_has_more(self._mod_search_offset < total_hits and bool(results))
        if results:
            self.mod_status_label.setText(
                "Проекты совместимы с выбранной версией Minecraft. Открой карточку для описания, галереи и версий."
            )

    def _start_next_mod_image_workers(self):
        # Не создаём 48 одновременных QThread/HTTP-соединений: это блокировало
        # прокрутку карточек на слабых ПК и вызывало скачки интерфейса.
        while self._mod_image_queue and self._mod_image_active < self._mod_image_limit:
            icon_url, card = self._mod_image_queue.pop(0)
            if card is None:
                continue
            worker = ModrinthImageWorker(icon_url, self)
            worker.loaded.connect(card.set_icon_bytes)
            worker.finished.connect(lambda current=worker: self._forget_mod_image_worker(current))
            self.mod_image_workers.append(worker)
            self._mod_image_active += 1
            self._retain_worker(worker)
            worker.start()

    def _forget_mod_image_worker(self, worker):
        if worker in self.mod_image_workers:
            self.mod_image_workers.remove(worker)
        self._mod_image_active = max(0, self._mod_image_active - 1)
        worker.deleteLater()
        self._start_next_mod_image_workers()

    def _release_aux_image_worker(self, worker):
        if worker in self.mod_image_workers:
            self.mod_image_workers.remove(worker)
        worker.deleteLater()

    def _mod_operation_failed(self, message: str):
        if hasattr(self, "mod_catalog_widget"):
            self.mod_catalog_widget.set_loading(False, message)
        self.mod_status_label.setText(message)
        source_label = {"modrinth": "Modrinth", "curseforge": "CurseForge", "fiercy": "Fiercy", "ftb": "FTB"}.get(self._catalog_source(), "Каталог")
        self._notify(f"Операция {source_label} не выполнена", message, "error", 7500)

    def open_modrinth_project_details(self, project: dict):
        try:
            if not isinstance(project, dict):
                raise ValueError("Карточка проекта имеет неверный формат.")
            project = dict(project)
            project_type = str(project.get("project_type", "mod")).lower().strip()
            project_id = str(project.get("project_id", "")).strip()
            if not re.fullmatch(r"[A-Za-z0-9_-]{2,64}", project_id):
                raise ValueError("Не удалось определить корректный ID проекта Modrinth.")
            if project_type not in {"mod", "resourcepack", "shader", "modpack"}:
                raise ValueError("Этот тип проекта Modrinth пока не поддерживается.")
            if not self._has_catalog_target_profile() and project_type != "modpack":
                self._notify("Сборка не выбрана", "Для модов сначала выбери сборку в верхней части каталога.", "info")
                return
            if self.mod_details_worker and self.mod_details_worker.isRunning():
                return
            game_version, loader = self._catalog_mod_compatibility() if self._has_catalog_target_profile() else ("", "")
            self._pending_details_project = project
            title = str(project.get("title", "Без названия"))[:120]
            self.mod_status_label.setText(f"Загружаем описание и версии «{title}»…")
            src = source_of(project_id, str(project.get("source", "")))
            if src == "curseforge":
                worker = CurseForgeDetailsWorker(project_id, game_version, loader, project_type, self)
            elif src == "fiercy":
                worker = SiteDetailsWorker(project_id, project_type, self)
            elif src == "ftb":
                worker = FTBDetailsWorker(project_id, game_version, loader, project_type, self)
            else:
                worker = ModrinthProjectDetailsWorker(project_id, game_version, loader, project_type, self)
            worker.loaded.connect(self._mod_details_loaded)
            worker.failed.connect(self._mod_operation_failed)
            self._retain_worker(worker)
            self.mod_details_worker = worker
            worker.start()
        except Exception as exc:
            log.exception("Не удалось открыть карточку проекта Modrinth")
            self._notify("Не удалось открыть проект", str(exc), "error", 7000)

    def _mod_details_loaded(self, payload: dict):
        try:
            if not isinstance(payload, dict):
                raise ValueError("Modrinth вернул неверный формат данных страницы.")
            project = payload.get("project", {})
            if not isinstance(project, dict):
                raise ValueError("Modrinth вернул неверное описание проекта.")
            project = dict(project)
            pending = getattr(self, "_pending_details_project", {})
            if isinstance(pending, dict):
                project.update({key: value for key, value in pending.items()
                                if key not in project or project.get(key) in (None, "", 0)})
            versions = payload.get("versions", [])
            if not isinstance(versions, list):
                versions = []
            versions = [item for item in versions if isinstance(item, dict)]
            project.setdefault("project_type", str(getattr(self, "_pending_details_project", {}).get(
                "project_type", "mod")))

            self._close_modrinth_details()
            page = ModrinthProjectDetailsDialog(project, versions, self)
            page.setStyleSheet(self.styleSheet())
            page.backRequested.connect(self._close_modrinth_details)
            page.installRequested.connect(
                lambda version_id, selected=dict(project): self._install_from_modrinth_details(selected, version_id)
            )
            _game_version, active_loader = self._catalog_mod_compatibility() if self._has_catalog_target_profile() else ("", "vanilla")
            if str(project.get("project_type", "mod")) == "mod" and active_loader == "vanilla":
                page.install_button.setEnabled(False)
                page.install_button.setText("Сначала выбери загрузчик")
                page.install_button.setToolTip(
                    "Для установки мода выбери Fabric, Forge, NeoForge или Quilt в параметрах сборки"
                )
            self.modrinth_details_page = page
            self.mod_catalog_stack.addWidget(page)
            self.mod_catalog_stack.setCurrentWidget(page)
            self.catalog_controls_widget.hide()

            icon_url = str(project.get("icon_url", ""))
            if icon_url.startswith("https://"):
                worker = ModrinthImageWorker(icon_url, self)
                worker.loaded.connect(page.set_project_icon)
                worker.finished.connect(lambda current=worker: self._release_aux_image_worker(current))
                self.mod_image_workers.append(worker)
                self._retain_worker(worker)
                worker.start()
        except Exception as exc:
            log.exception("Не удалось показать страницу подробностей Modrinth")
            self._notify("Не удалось открыть подробности", str(exc), "error", 7000)
        finally:
            self._pending_details_project = {}

    def _install_from_modrinth_details(self, project: dict, version_id: str = ""):
        self._close_modrinth_details()
        self.install_modrinth_project(project, version_id)

    def _close_modrinth_details(self):
        page = getattr(self, "modrinth_details_page", None)
        if page is not None:
            try:
                page.dispose_preview()
                self.mod_catalog_stack.removeWidget(page)
                page.hide()
                page.setParent(None)
                page.deleteLater()
            except RuntimeError:
                pass
            self.modrinth_details_page = None
        if hasattr(self, "catalog_controls_widget"):
            self.catalog_controls_widget.show()
        if hasattr(self, "mod_catalog_stack") and hasattr(self, "mod_catalog_page"):
            self.mod_catalog_stack.setCurrentWidget(self.mod_catalog_page)

    def install_modrinth_project(self, project: dict, version_id: str = ""):
        project_type = str(project.get("project_type", "mod")).lower()
        project_id = str(project.get("project_id", "")).strip()
        if not project_id:
            self._notify("Каталог не вернул ID проекта", "Не удалось определить проект для установки.", "error")
            return
        profile = self._catalog_target_profile()
        profile_id = str(profile.get("id", ""))
        if project_type != "modpack" and not profile:
            self._notify("Сначала выбери сборку", "Вверху каталога выбери, куда установить мод или дополнение.", "warning")
            return
        game_version = str(profile.get("minecraft_version", "")) if profile else ""
        loader = str(profile.get("loader", "vanilla")).lower() if profile else ""
        if project_type != "modpack" and not game_version:
            self._notify("Не выбрана версия Minecraft", "В выбранной сборке не указана версия Minecraft.", "warning")
            return
        if project_type == "mod" and loader == "vanilla":
            self._notify("Для модов нужен загрузчик", "Выбранная сборка Vanilla. Создай новую сборку с Fabric, Forge, NeoForge или Quilt.", "warning")
            return

        if project_type == "modpack":
            instance_dir = user_data_dir() / "modpack-downloads"
            instance_dir.mkdir(parents=True, exist_ok=True)
        else:
            instance_dir = self.profile_manager.instance_dir(profile_id)

        # Несколько загрузок могут идти одновременно, но один проект в одну
        # сборку не ставим повторно, пока предыдущая операция не завершилась.
        task_key = (profile_id, project_type, project_id)
        for task in self._mod_install_tasks.values():
            if task.get("task_key") == task_key:
                self._notify("Уже добавлено в очередь", f"«{project.get('title', project_id)}» уже скачивается или ожидает очереди.", "info")
                return
        task_id = uuid.uuid4().hex
        task = {
            "id": task_id,
            "task_key": task_key,
            "project": dict(project),
            "project_id": project_id,
            "project_type": project_type,
            "project_name": str(project.get("title", project_id)),
            "profile_id": profile_id,
            "profile_name": str(profile.get("name", "")) if profile else "",
            "game_version": game_version,
            "loader": loader,
            "instance_dir": str(instance_dir),
            "version_id": str(version_id or ""),
            "paths": None,
            "error": "",
            "warnings": [],
            "control": DownloadTaskControl(),
        }
        self._mod_install_tasks[task_id] = task
        self._register_download_task(
            task_id, task["project_name"],
            f"{project_type.title()} · {task['profile_name'] or 'Загрузка/импорт сборки'}",
            control=task["control"], cancel_callback=self._cancel_modrinth_task_by_id,
            state="queued",
        )
        self._mod_install_queue.append(task_id)
        self.mod_catalog_widget.set_project_state(project_id, "queued", "В очереди")
        self.mod_status_label.setText(
            f"«{task['project_name']}» добавлено в очередь для «{task['profile_name'] or 'загрузки сборки'}». "
            f"Активных загрузок: {len(self._mod_install_active)}/{self._mod_install_max_parallel}."
        )
        self._start_next_mod_installations()

    def _start_next_mod_installations(self):
        while self._mod_install_queue and len(self._mod_install_active) < self._mod_install_max_parallel:
            task_id = self._mod_install_queue.pop(0)
            task = self._mod_install_tasks.get(task_id)
            if not task:
                continue
            install_cls = {"curseforge": CurseForgeInstallWorker, "fiercy": SiteInstallWorker,
                           "ftb": FTBInstallWorker}.get(
                source_of(task["project_id"], str(task["project"].get("source", ""))), ModrinthInstallWorker)
            worker = install_cls(
                task["project_id"], task["game_version"], task["loader"], task["instance_dir"],
                task["project_type"], task["version_id"], self,
                download_control=task["control"], rate_limiter=self.download_rate_limiter,
            )
            task["worker"] = worker
            self._update_download_task(task_id, worker=worker, state="downloading")
            relay = ModInstallTaskRelay(self)
            task["relay"] = relay
            relay.result.connect(self._mod_install_worker_result)
            relay.progress.connect(self._mod_install_progress)
            relay.warnings.connect(self._mod_install_worker_warnings)
            relay.finished.connect(self._mod_install_worker_finished)
            worker.completed.connect(lambda paths, key=task_id, bridge=relay: bridge.result.emit(key, paths, ""))
            worker.failed.connect(lambda message, key=task_id, bridge=relay: bridge.result.emit(key, None, message))
            worker.cancelled.connect(lambda key=task_id, bridge=relay: bridge.result.emit(key, None, "__cancelled__"))
            worker.progress.connect(lambda message, key=task_id, bridge=relay: bridge.progress.emit(key, str(message)))
            worker.warnings.connect(lambda items, key=task_id, bridge=relay: bridge.warnings.emit(key, items))
            worker.finished.connect(lambda key=task_id, bridge=relay: bridge.finished.emit(key))
            self._mod_install_active[task_id] = worker
            self._retain_worker(worker)
            self.mod_install_worker = worker
            if task.get("profile_id") == self.catalog_profile_id:
                self.mod_catalog_widget.set_project_state(task["project_id"], "downloading", "Скачивание")
            worker.start()

    def _mod_install_progress(self, task_id: str, message: str):
        task = self._mod_install_tasks.get(task_id)
        if not task:
            return
        if task.get("project_type") == "modpack" or task.get("profile_id") == self.catalog_profile_id:
            self.mod_catalog_widget.set_project_state(task["project_id"], "downloading", str(message)[:70])
        self.mod_status_label.setText(str(message))
        self._parse_download_progress(task_id, str(message), -1)

    def _mod_install_worker_warnings(self, task_id: str, warnings) -> None:
        task = self._mod_install_tasks.get(task_id)
        if task is not None:
            task["warnings"] = [str(item)[:260] for item in list(warnings or [])[:32]]

    def _cancel_modrinth_task_by_id(self, task_id: str) -> None:
        task = self._mod_install_tasks.get(str(task_id))
        if task is None:
            return
        if task_id in self._mod_install_queue:
            self._mod_install_queue.remove(task_id)
            self._mod_install_tasks.pop(task_id, None)
            self._update_download_task(task_id, state="cancelled", details="Убрано из очереди.", speed_label="")
            if task.get("project_type") == "modpack" or task.get("profile_id") == self.catalog_profile_id:
                self.mod_catalog_widget.set_project_state(task["project_id"], "idle", "")
            self.mod_status_label.setText(f"«{task['project_name']}» убрано из очереди.")
            self._start_next_mod_installations()
            return
        worker = self._mod_install_active.get(task_id)
        if worker is not None and worker.isRunning():
            task["cancel_requested"] = True
            worker.cancel()
            self._update_download_task(task_id, state="cancelling", details="Останавливаем загрузку…")
            if task.get("project_type") == "modpack" or task.get("profile_id") == self.catalog_profile_id:
                self.mod_catalog_widget.set_project_state(task["project_id"], "cancelling", "Остановка…")

    def _mod_install_worker_result(self, task_id: str, paths, error: str):
        task = self._mod_install_tasks.get(task_id)
        if not task:
            return
        task["paths"] = list(paths or []) if error == "" else None
        task["error"] = str(error or "")

    def _write_modrinth_install_metadata(self, task: dict, paths: list[str]):
        if not task.get("profile_id") or not paths:
            return
        instance = self.profile_manager.instance_dir(str(task["profile_id"])).resolve()
        metadata_path = instance / ".fiercy" / "modrinth-installed.json"
        metadata_path.parent.mkdir(parents=True, exist_ok=True)
        old = {}
        if metadata_path.is_file():
            try:
                old = json.loads(metadata_path.read_text(encoding="utf-8"))
            except (OSError, ValueError, TypeError):
                old = {}
        if isinstance(old, dict) and isinstance(old.get("files"), dict):
            files = dict(old["files"])
        elif isinstance(old, dict):
            files = {}
            # Миграция старого формата filename -> project data.
            for filename, record in old.items():
                if filename == "schema" or not isinstance(record, dict):
                    continue
                file_type = str(record.get("project_type", "mod"))
                folder = {"mod": "mods", "resourcepack": "resourcepacks", "shader": "shaderpacks"}.get(file_type, "mods")
                files[f"{folder}/{Path(str(filename)).name}"] = dict(record)
        else:
            files = {}
        project_data = dict(task.get("project", {}) or {})
        project_data.update({
            "project_id": task["project_id"],
            "title": task["project_name"],
            "project_type": task["project_type"],
        })
        for raw_path in paths:
            source_path = Path(raw_path)
            if source_path.is_symlink() or not source_path.is_file():
                continue
            file_path = source_path.resolve()
            try:
                relative = file_path.relative_to(instance).as_posix()
            except ValueError:
                log.warning("Пропущен файл Modrinth вне папки профиля: %s", file_path)
                continue
            files[relative] = project_data
        payload = {"schema": 2, "files": files}
        temp_path = metadata_path.with_suffix(".tmp")
        temp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temp_path, metadata_path)

    def _mod_install_worker_finished(self, task_id: str):
        task = self._mod_install_tasks.pop(task_id, None)
        worker = self._mod_install_active.pop(task_id, None)
        if self.mod_install_worker is worker:
            self.mod_install_worker = next(iter(self._mod_install_active.values()), None)
        if worker is not None:
            worker.deleteLater()
        if task is not None and task.get("relay") is not None:
            task["relay"].deleteLater()
        if task is None:
            self._start_next_mod_installations()
            return
        if task.get("cancel_requested") or task.get("error") == "__cancelled__":
            self._update_download_task(task_id, state="cancelled", details="Загрузка остановлена пользователем.", speed_label="")
            if task.get("project_type") == "modpack" or task.get("profile_id") == self.catalog_profile_id:
                self.mod_catalog_widget.set_project_state(task["project_id"], "idle", "")
            self.mod_status_label.setText(f"Загрузка «{task['project_name']}» остановлена.")
            self._start_next_mod_installations()
            return
        if task.get("error"):
            self._update_download_task(task_id, state="failed", details=str(task.get("error", ""))[:260], speed_label="")
            if task.get("project_type") == "modpack" or task.get("profile_id") == self.catalog_profile_id:
                self.mod_catalog_widget.set_project_state(task["project_id"], "failed", "Не удалось скачать")
            message = f"Не удалось установить «{task['project_name']}»: {task['error']}"
            self.mod_status_label.setText(message)
            source_label = {"modrinth": "Modrinth", "curseforge": "CurseForge", "fiercy": "Fiercy", "ftb": "FTB"}.get(
                source_of(task.get("project_id", ""), str((task.get("project") or {}).get("source", ""))), "Каталог")
            self._notify(f"Не удалось установить из {source_label}", message, "error", 7500)
        else:
            paths = list(task.get("paths") or [])
            if not paths:
                self._update_download_task(task_id, state="failed", details="Источник не вернул файлы для установки.", speed_label="")
                self.mod_catalog_widget.set_project_state(task["project_id"], "failed", "Нет файлов")
            elif task["project_type"] == "modpack":
                self.mod_catalog_widget.set_project_state(task["project_id"], "downloading", "Установка сборки")
                self._start_downloaded_modpack_import(
                    str(paths[0]), "", download_task_id=task_id,
                    project_id=str(task.get("project_id", "")),
                )
            else:
                self._update_download_task(task_id, state="completed", progress=100,
                                           details="Файлы загружены и проверены.", speed_label="")
                try:
                    self._write_modrinth_install_metadata(task, paths)
                except Exception:
                    log.exception("Не удалось сохранить связь установленных файлов с Modrinth")
                if task["profile_id"] == self.catalog_profile_id:
                    self._refresh_catalog_project_states()
                if task["profile_id"] == self.active_profile_id:
                    self._refresh_mod_list()
                names = ", ".join(Path(path).name for path in paths)
                profile_name = task.get("profile_name") or "выбранную папку"
                self.mod_status_label.setText(f"Установлено в «{profile_name}»: {names}")
                self._notify("Контент установлен", f"{task['project_name']}\nСборка: {profile_name}\n{names}", "success")
                if task.get("warnings"):
                    warning_text = "Основной мод установлен, но некоторые зависимости не удалось скачать автоматически:\n" + "\n".join(task["warnings"][:8])
                    self._notify("Мод установлен не полностью", warning_text, "warning", 9000)
        self._start_next_mod_installations()

    def cancel_modrinth_install(self, project: dict):
        if not isinstance(project, dict):
            return
        project_id = str(project.get("project_id", "")).strip()
        project_type = str(project.get("project_type", "mod")).lower()
        candidates = [
            (task_id, task) for task_id, task in self._mod_install_tasks.items()
            if task.get("project_id") == project_id and task.get("project_type") == project_type
            and (task.get("profile_id") == self.catalog_profile_id or project_type == "modpack")
        ]
        if not candidates:
            return
        task_id, task = candidates[0]
        self._cancel_modrinth_task_by_id(task_id)

    def remove_modrinth_project(self, project: dict):
        profile = self._catalog_target_profile()
        if not profile:
            self._notify("Сборка не выбрана", "Выбери сборку в верхней части каталога.", "warning")
            return
        project_id = str(project.get("project_id", ""))
        if not project_id:
            return
        answer = QMessageBox.question(
            self, "Удалить дополнение",
            f"Удалить файлы «{project.get('title', project_id)}» из сборки «{profile.get('name', '')}»?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        instance = self.profile_manager.instance_dir(str(profile["id"])).resolve()
        metadata_path = instance / ".fiercy" / "modrinth-installed.json"
        if not metadata_path.is_file():
            self._notify("Нет данных об установке", "Этот файл не был установлен через каталог Modrinth.", "info")
            return
        try:
            data = json.loads(metadata_path.read_text(encoding="utf-8"))
            raw_files = data.get("files", {}) if isinstance(data, dict) else {}
            if not isinstance(raw_files, dict):
                raw_files = {}
            if not raw_files and isinstance(data, dict):
                # Совместимость с ранним форматом: filename -> project metadata.
                for filename, record in data.items():
                    if filename == "schema" or not isinstance(record, dict):
                        continue
                    folder = {"mod": "mods", "resourcepack": "resourcepacks", "shader": "shaderpacks"}.get(
                        str(record.get("project_type", "mod")), "mods")
                    raw_files[f"{folder}/{Path(str(filename)).name}"] = record
            removed = []
            kept = {}
            for relative, record in raw_files.items():
                if not isinstance(record, dict) or str(record.get("project_id", "")) != project_id:
                    kept[relative] = record
                    continue
                rel_path = Path(str(relative))
                if rel_path.is_absolute() or ".." in rel_path.parts or not rel_path.parts or rel_path.parts[0] not in {"mods", "resourcepacks", "shaderpacks"}:
                    kept[relative] = record
                    continue
                candidate = instance / rel_path
                if candidate.is_symlink():
                    kept[relative] = record
                    continue
                if not candidate.exists() and candidate.suffix.lower() == ".jar":
                    disabled_candidate = candidate.with_name(candidate.name + ".disabled")
                    if disabled_candidate.exists() and not disabled_candidate.is_symlink():
                        candidate = disabled_candidate
                resolved = candidate.resolve()
                if instance not in resolved.parents or not resolved.is_file():
                    kept[relative] = record
                    continue
                resolved.unlink()
                removed.append(str(relative))
            if not removed:
                self._notify("Файлы не найдены", "В выбранной сборке не нашлись файлы этого проекта.", "warning")
                return
            temp = metadata_path.with_suffix(".tmp")
            temp.write_text(json.dumps({"schema": 2, "files": kept}, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(temp, metadata_path)
            self._refresh_catalog_project_states()
            if str(profile["id"]) == self.active_profile_id:
                self._refresh_mod_list()
            self.mod_status_label.setText(f"Удалено файлов проекта «{project.get('title', project_id)}»: {len(removed)}")
            self._notify("Проект удалён", f"Удалено файлов: {len(removed)}", "success")
        except Exception as exc:
            log.exception("Не удалось удалить проект Modrinth")
            self._notify("Не удалось удалить проект", str(exc), "error", 7000)
