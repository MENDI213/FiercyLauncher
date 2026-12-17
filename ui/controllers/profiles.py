from __future__ import annotations

from ui.rows import ProfileRow


import logging
from pathlib import Path

from PyQt5.QtCore import Qt, QTimer, QUrl, QSize
from PyQt5.QtGui import QDesktopServices
from PyQt5.QtWidgets import (
    QWidget, QLabel, QVBoxLayout, QHBoxLayout, QLineEdit, QListWidgetItem, QInputDialog,
)

from core.minecraft_service import LoaderVersionListWorker
from core.profile_manager import ProfileError
from core.fiercy_pack import PACK_ID

log = logging.getLogger("fiercy.ui")



class ProfilesMixin:
    """Логика раздела «profiles» (вынесена из прежнего монолитного LauncherWindow)."""

    def _profile_workspace_changed(self, index: int):
        if index == 0:
            QTimer.singleShot(0, self.search_mods)
        elif index == 1:
            self._refresh_profiles()
            self._refresh_mod_list()
        elif index == 2:
            self._refresh_create_profile_versions()

    # -------------------------- Profiles --------------------------
    def _refresh_profiles(self):
        profiles = self.profile_manager.all()
        combo = getattr(self, "profiles_combo", None)
        if combo is not None:
            combo.blockSignals(True)
            combo.clear()
            for profile in profiles:
                combo.addItem(profile["name"], profile["id"])
            if not profiles:
                combo.addItem("Сборки пока не созданы", None)
            pos = combo.findData(self.active_profile_id)
            if pos >= 0:
                combo.setCurrentIndex(pos)
            combo.blockSignals(False)
        profile_list = getattr(self, "profiles_list", None)
        if profile_list is not None:
            profile_list.blockSignals(True)
            profile_list.clear()
            for profile in profiles:
                profile_id = str(profile.get("id", ""))
                version = str(profile.get("minecraft_version") or "Minecraft не установлен")
                loader = str(profile.get("loader", "vanilla")).upper()
                loader_version = str(profile.get("loader_version", "")).strip()
                if loader_version:
                    loader += " " + loader_version
                item = QListWidgetItem()
                item.setData(Qt.UserRole, profile_id)
                item.setData(Qt.UserRole + 1, " ".join((
                    str(profile.get("name", "")), version, loader,
                    str(profile.get("instance_folder") or profile_id),
                )).casefold())
                item.setSizeHint(QSize(220, 60))
                profile_list.addItem(item)
                profile_list.setItemWidget(item, ProfileRow(profile, profile_id == self.active_profile_id, profile_list))
                if profile_id == self.active_profile_id:
                    profile_list.setCurrentItem(item)
            if hasattr(self, "profiles_empty"):
                self.profiles_empty.setVisible(not profiles)
                profile_list.setVisible(bool(profiles))
            profile_list.blockSignals(False)
            self._filter_profile_cards()
        target_combo = getattr(self, "catalog_profile_combo", None)
        if target_combo is not None:
            target_combo.blockSignals(True)
            target_combo.clear()
            target_combo.addItem("Выбери сборку для установки…", "")
            for profile in profiles:
                target_combo.addItem(f"{profile['name']}  ·  {profile.get('minecraft_version', '?')} / {profile.get('loader', 'vanilla')}", profile["id"])
            if self.catalog_profile_id and not self.profile_manager.get(str(self.catalog_profile_id)):
                self.catalog_profile_id = self.active_profile_id if self.profile_manager.get(self.active_profile_id) else ""
            target_pos = target_combo.findData(self.catalog_profile_id)
            target_combo.setCurrentIndex(max(0, target_pos))
            target_combo.blockSignals(False)
            target_profile = self._catalog_target_profile()
            if target_profile:
                self.catalog_target_hint.setText(
                    f"Новые дополнения установятся в «{target_profile.get('name')}» "
                    f"({target_profile.get('minecraft_version', '?')} · {target_profile.get('loader', 'vanilla')})."
                )
            else:
                self.catalog_target_hint.setText("Сначала выбери сборку. Готовые сборки можно скачать отдельно.")
        has_profile = self._has_active_profile()
        for name in ("rename_profile_button", "delete_profile_button", "save_profile_button",
                     "install_profile_button", "play_profile_button"):
            widget = getattr(self, name, None)
            if widget is not None:
                widget.setEnabled(has_profile)
        if hasattr(self, "create_profile_button"):
            self.create_profile_button.setEnabled(True)
        self._update_profile_folder_label()
        if not has_profile and hasattr(self, "mod_content_type_combo"):
            self.mod_content_type_combo.blockSignals(True)
            self._set_combo_value(self.mod_content_type_combo, "modpack")
            self.mod_content_type_combo.blockSignals(False)
            if hasattr(self, "profile_tabs"):
                self.profile_tabs.setCurrentIndex(0)
        if hasattr(self, "profile_mod_list"):
            self._refresh_mod_list()
        if hasattr(self, "fiercyzombi_status"):
            self._refresh_fiercyzombi_card()
        if hasattr(self, "mod_catalog_widget"):
            self._refresh_catalog_project_states()
        self._refresh_play_buttons()

    def _filter_profile_cards(self, *_args) -> None:
        profile_list = getattr(self, "profiles_list", None)
        if profile_list is None:
            return
        query = " ".join(str(self.profiles_search_edit.text() or "").casefold().split())             if hasattr(self, "profiles_search_edit") else ""
        visible = 0
        for index in range(profile_list.count()):
            item = profile_list.item(index)
            searchable = str(item.data(Qt.UserRole + 1) or "")
            show = not query or query in searchable
            item.setHidden(not show)
            if show:
                visible += 1
        if hasattr(self, "profiles_search_edit"):
            self.profiles_search_edit.setToolTip(
                f"Найдено сборок: {visible}" if query else "Поиск по названию, версии, загрузчику и папке"
            )

    def _profile_card_clicked(self, item: QListWidgetItem) -> None:
        profile_id = str(item.data(Qt.UserRole) or "")
        if profile_id and profile_id != self.active_profile_id:
            self._set_active_profile(profile_id)

    def _profile_page_combo_changed(self, index: int):
        if index < 0:
            return
        profile_id = self.profiles_combo.itemData(index)
        if profile_id:
            self._set_active_profile(str(profile_id))

    def _set_active_profile(self, profile_id: str):
        if not self.profile_manager.get(profile_id):
            return
        self.active_profile_id = profile_id
        self.catalog_profile_id = profile_id
        self.settings.setValue("profiles/active", profile_id)
        self.settings.sync()
        self._refresh_profiles()
        self._refresh_profile_setup_controls()
        self._refresh_mod_list()
        self._load_minecraft_options()
        if self.stack.currentIndex() == 1 and hasattr(self, "profile_workspace"):
            self._switch_profile_workspace(1)
            self.profile_tabs.setCurrentIndex(0)

    @staticmethod
    def _set_combo_value(combo, value: str):
        pos = combo.findData(value)
        if pos < 0 and value:
            combo.addItem(value, value)
            pos = combo.findData(value)
        if pos >= 0:
            combo.setCurrentIndex(pos)

    def _refresh_profile_setup_controls(self):
        if not hasattr(self, "profile_setup_version_combo"):
            return
        profile = self._active_profile()
        saved_minecraft = str(profile.get("minecraft_version", ""))
        self.profile_setup_version_combo.blockSignals(True)
        self.profile_setup_version_combo.clear()
        versions = self._visible_minecraft_versions()
        for item in versions:
            version_id = str(item.get("id", ""))
            if version_id:
                self.profile_setup_version_combo.addItem(self._version_display_name(item), version_id)
        saved_index = self.profile_setup_version_combo.findData(saved_minecraft)
        if saved_index >= 0:
            self.profile_setup_version_combo.setCurrentIndex(saved_index)
        elif self.profile_setup_version_combo.count():
            release = next((item for item in versions if str(item.get("type", "")).lower() == "release"), None)
            fallback = str(release.get("id", "")) if release else str(versions[0].get("id", ""))
            fallback_index = self.profile_setup_version_combo.findData(fallback)
            self.profile_setup_version_combo.setCurrentIndex(max(0, fallback_index))
        self.profile_setup_version_combo.blockSignals(False)
        self.profile_setup_version_combo.setEnabled(False)
        self.profile_setup_loader_combo.blockSignals(True)
        self._set_combo_value(self.profile_setup_loader_combo, str(profile.get("loader", "vanilla")))
        self.profile_setup_loader_combo.blockSignals(False)
        self.profile_setup_loader_combo.setEnabled(False)
        if hasattr(self, "neoforge_download_button"):
            self.neoforge_download_button.setVisible(
                str(profile.get("loader", "vanilla")).lower() == "neoforge"
            )
        self._load_profile_loader_versions(preserve=str(profile.get("loader_version", "")))
        self.profile_setup_version_combo.setEnabled(False)
        self.profile_setup_loader_combo.setEnabled(False)
        self._update_profile_folder_label()

    def open_neoforge_download(self):
        if str(self.profile_setup_loader_combo.currentData() or "") != "neoforge":
            return
        version = str(self.profile_setup_loader_version_combo.currentData() or "").strip()
        if not version and self.profile_setup_loader_version_combo.count() > 1:
            version = str(self.profile_setup_loader_version_combo.itemData(1) or "").strip()
        if not version:
            self._notify(
                "Список NeoForge ещё загружается",
                "Подожди, пока появятся версии NeoForge для выбранной версии Minecraft.",
                "info",
            )
            return
        from urllib.parse import quote
        url = (
            "https://maven.neoforged.net/releases/net/neoforged/neoforge/"
            f"{quote(version)}/neoforge-{quote(version)}-installer.jar"
        )
        installer_dir = self.game_root / ".fiercy" / "installers"
        installer_dir.mkdir(parents=True, exist_ok=True)
        target = installer_dir / f"neoforge-{version}-installer.jar"
        QDesktopServices.openUrl(QUrl(url))
        self._open_folder(installer_dir)
        self._notify(
            "Открыта официальная загрузка NeoForge",
            f"Сохрани файл как {target.name} в папку {installer_dir}. Затем нажми «Установить / проверить». "
            "Лаунчер проверит JAR и запустит установщик автоматически.",
            "info", 9000,
        )

    def _profile_setup_version_changed(self, *_args):
        self._load_profile_loader_versions()
        self._profile_setup_changed()

    def _profile_setup_loader_changed(self, *_args):
        if hasattr(self, "neoforge_download_button"):
            self.neoforge_download_button.setVisible(
                str(self.profile_setup_loader_combo.currentData() or "") == "neoforge"
            )
        self._load_profile_loader_versions()
        self._profile_setup_changed()

    def _profile_setup_changed(self, *_args):
        if not hasattr(self, "profile_setup_status") or not self._has_active_profile():
            return
        profile = self._active_profile()
        selected = {
            "minecraft_version": str(self.profile_setup_version_combo.currentData() or ""),
            "loader": str(self.profile_setup_loader_combo.currentData() or "vanilla"),
            "loader_version": str(self.profile_setup_loader_version_combo.currentData() or ""),
        }
        if any(str(profile.get(key, "")) != value for key, value in selected.items()):
            self.profile_setup_status.setText("Есть несохранённые параметры сборки. Нажми «Сохранить параметры».")

    def _load_profile_loader_versions(self, preserve: str = ""):
        if not hasattr(self, "profile_setup_loader_version_combo"):
            return
        loader = str(self.profile_setup_loader_combo.currentData() or "vanilla")
        minecraft = str(self.profile_setup_version_combo.currentData() or "")
        # Do not carry a Forge/Fabric version into a different loader or MC line.
        # Only _refresh_profile_setup_controls passes a saved version to preserve.
        self._pending_loader_version = str(preserve or "")
        self._pending_loader_context = (loader, minecraft)
        self.profile_setup_loader_version_combo.blockSignals(True)
        self.profile_setup_loader_version_combo.clear()
        self.profile_setup_loader_version_combo.addItem("Последняя стабильная", "")
        self.profile_setup_loader_version_combo.blockSignals(False)
        self.profile_setup_loader_version_combo.setEnabled(loader != "vanilla")
        if loader == "vanilla":
            self.profile_setup_status.setText("Vanilla не требует отдельной версии загрузчика.")
            return
        if not minecraft:
            self.profile_setup_status.setText("Сначала выбери версию Minecraft.")
            return
        self.profile_setup_status.setText(f"Загружаем версии {loader.title()} для Minecraft {minecraft}…")
        worker = LoaderVersionListWorker(loader, minecraft, self, self.game_root / ".fiercy" / "cache")
        worker.loaded.connect(self._profile_loader_versions_loaded)
        worker.failed.connect(self._profile_loader_versions_failed)
        self._retain_worker(worker)
        self.profile_loader_worker = worker
        worker.start()

    def _profile_loader_versions_loaded(self, loader: str, minecraft: str, versions: list):
        if (loader != str(self.profile_setup_loader_combo.currentData() or "vanilla")
                or minecraft != str(self.profile_setup_version_combo.currentData() or "")):
            return
        pending_context = getattr(self, "_pending_loader_context", None)
        current = (str(getattr(self, "_pending_loader_version", ""))
                   if pending_context == (loader, minecraft) else "")
        self._pending_loader_version = ""
        self._pending_loader_context = None
        self.profile_setup_loader_version_combo.blockSignals(True)
        self.profile_setup_loader_version_combo.clear()
        self.profile_setup_loader_version_combo.addItem("Последняя стабильная", "")
        for version in versions:
            self.profile_setup_loader_version_combo.addItem(str(version), str(version))
        if current and self.profile_setup_loader_version_combo.findData(current) < 0:
            self.profile_setup_loader_version_combo.addItem(current, current)
        pos = self.profile_setup_loader_version_combo.findData(current)
        self.profile_setup_loader_version_combo.setCurrentIndex(pos if pos >= 0 else 0)
        self.profile_setup_loader_version_combo.blockSignals(False)
        self.profile_setup_loader_version_combo.setEnabled(bool(versions) or bool(current))
        self.profile_setup_status.setText(
            f"Доступно стабильных версий {loader.title()}: {len(versions)}. Можно оставить последнюю стабильную."
            if versions else "Список версий пуст. Попробуй другую версию Minecraft или оставь выбор «последняя стабильная»."
        )

    def _profile_loader_versions_failed(self, loader: str, minecraft: str, message: str):
        if (loader != str(self.profile_setup_loader_combo.currentData() or "vanilla")
                or minecraft != str(self.profile_setup_version_combo.currentData() or "")):
            return
        self.profile_setup_loader_version_combo.setEnabled(True)
        self.profile_setup_status.setText(
            f"Не удалось загрузить список версий {loader.title()} для Minecraft {minecraft}. "
            "Можно оставить «Последняя стабильная» или проверить подключение к интернету. " + str(message)
        )

    def save_profile_setup(self, show_notice: bool = True) -> bool:
        if not self._has_active_profile():
            if show_notice:
                self._notify("Сборка не выбрана", "Сначала создай сборку.", "info")
            return False
        profile = self._active_profile()
        loader_version = str(self.profile_setup_loader_version_combo.currentData() or "").strip()
        try:
            fields = {"loader_version": loader_version}
            if loader_version != str(profile.get("loader_version", "")):
                fields["installed_version_id"] = ""
            self.profile_manager.update(self.active_profile_id, **fields)
            self._update_profile_folder_label()
            self.profile_setup_status.setText("Версия загрузчика сохранена. Если она изменилась, установи сборку заново.")
            if show_notice:
                self._notify("Сохранено", f"{str(profile.get('loader', 'vanilla')).title()} · "
                             f"{loader_version or 'последняя стабильная'}", "success")
            return True
        except Exception as exc:
            self._notify("Не удалось сохранить версию загрузчика", str(exc), "error")
            return False

    def _update_profile_folder_label(self):
        profile = self._active_profile()
        has_profile = self._has_active_profile()
        if hasattr(self, "profile_folder_label"):
            if has_profile:
                loader = str(profile.get("loader", "vanilla")).title()
                self.profile_folder_label.setText(
                    f"{profile.get('minecraft_version') or '—'}  ·  {loader}  ·  {self._instance_dir().name}")
                self.profile_folder_label.setToolTip(str(self._instance_dir()))
            else:
                self.profile_folder_label.setText("Создай сборку, чтобы управлять модами.")
                self.profile_folder_label.setToolTip("")
        if hasattr(self, "profile_summary_label"):
            self.profile_summary_label.setText(str(profile.get("name", "Без названия")) if has_profile else "Нет сборок")
        if hasattr(self, "profile_setup_version_combo"):
            self.profile_setup_version_combo.setEnabled(False)
        if hasattr(self, "profile_setup_loader_combo"):
            self.profile_setup_loader_combo.setEnabled(False)
        if hasattr(self, "profile_setup_loader_version_combo"):
            self.profile_setup_loader_version_combo.setEnabled(
                has_profile and str(self.profile_setup_loader_combo.currentData() or "vanilla") != "vanilla"
            )

    def create_profile(self):
        """Open the embedded profile-creation page; no separate dialog is shown."""
        if not self.versions:
            self._notify("Список Minecraft ещё загружается", "Подожди, пока обновится список официальных версий.",
                         "info")
            return
        if self.profile_workspace.currentIndex() == 2:
            self._refresh_create_profile_versions()
        else:
            self._switch_profile_workspace(2)
        self.create_profile_name_edit.setFocus()

    def _refresh_create_profile_versions(self):
        if not hasattr(self, "create_profile_version_combo"):
            return
        current = str(self.create_profile_version_combo.currentData() or "")
        versions = self._visible_minecraft_versions()
        self.create_profile_version_combo.blockSignals(True)
        self.create_profile_version_combo.clear()
        for item in versions:
            version_id = str(item.get("id", ""))
            if version_id:
                self.create_profile_version_combo.addItem(self._version_display_name(item), version_id)
        preferred = current or str(self.remote_versions_config.get("recommended_minecraft_version", ""))
        index = self.create_profile_version_combo.findData(preferred)
        if index < 0:
            release = next((item for item in versions if str(item.get("type", "")).lower() == "release"), None)
            fallback = str(release.get("id", "")) if release else (str(versions[0].get("id", "")) if versions else "")
            index = self.create_profile_version_combo.findData(fallback)
        if index >= 0:
            self.create_profile_version_combo.setCurrentIndex(index)
        self.create_profile_version_combo.blockSignals(False)
        self._load_create_profile_loader_versions()

    def _load_create_profile_loader_versions(self, *_args):
        if not hasattr(self, "create_profile_loader_combo"):
            return
        loader = str(self.create_profile_loader_combo.currentData() or "vanilla")
        minecraft = str(self.create_profile_version_combo.currentData() or "")
        combo = self.create_profile_loader_version_combo
        combo.blockSignals(True)
        combo.clear()
        combo.addItem("Последняя стабильная", "")
        combo.blockSignals(False)
        if loader == "vanilla":
            combo.setEnabled(False)
            self.create_profile_status.setText("Vanilla не требует отдельной версии загрузчика.")
            return
        combo.setEnabled(False)
        self.create_profile_status.setText(f"Загружаем версии {loader.title()} для Minecraft {minecraft}…")
        from core.minecraft_service import LoaderVersionListWorker
        worker = LoaderVersionListWorker(loader, minecraft, self, self.game_root / ".fiercy" / "cache")
        worker.loaded.connect(self._create_profile_loader_versions_loaded)
        worker.failed.connect(self._create_profile_loader_versions_failed)
        self._retain_worker(worker)
        self._create_profile_loader_worker = worker
        worker.start()

    def _create_profile_loader_versions_loaded(self, loader: str, minecraft: str, versions: list):
        if loader != str(self.create_profile_loader_combo.currentData() or "vanilla"):
            return
        if minecraft != str(self.create_profile_version_combo.currentData() or ""):
            return
        combo = self.create_profile_loader_version_combo
        combo.blockSignals(True)
        combo.clear()
        combo.addItem("Последняя стабильная", "")
        for version in versions:
            combo.addItem(str(version), str(version))
        combo.blockSignals(False)
        combo.setEnabled(True)
        if versions:
            self.create_profile_status.setText(f"Найдено стабильных версий: {len(versions)}. Можно выбрать конкретную или оставить последнюю.")
        else:
            self.create_profile_status.setText("Список версий пуст. Можно оставить «Последняя стабильная» — лаунчер попробует получить актуальную версию при установке.")

    def _create_profile_loader_versions_failed(self, loader: str, minecraft: str, message: str):
        if loader != str(self.create_profile_loader_combo.currentData() or "vanilla"):
            return
        if minecraft != str(self.create_profile_version_combo.currentData() or ""):
            return
        self.create_profile_loader_version_combo.setEnabled(True)
        self.create_profile_status.setText(f"Не удалось получить список версий. Можно попробовать последнюю стабильную. {message}")

    def _submit_create_profile(self):
        values = {
            "name": self.create_profile_name_edit.text().strip(),
            "minecraft_version": str(self.create_profile_version_combo.currentData() or ""),
            "loader": str(self.create_profile_loader_combo.currentData() or "vanilla"),
            "loader_version": str(self.create_profile_loader_version_combo.currentData() or ""),
        }
        if not values["name"]:
            self.create_profile_status.setText("Укажи название сборки.")
            self.create_profile_name_edit.setFocus()
            return
        if not values["minecraft_version"]:
            self.create_profile_status.setText("Выбери версию Minecraft.")
            return
        try:
            profile = self.profile_manager.create(
                values["name"], description="Игровая сборка FiercyLauncher",
                minecraft_version=values["minecraft_version"], loader=values["loader"],
                loader_version=values["loader_version"], storage_root="shared", kind="custom",
            )
            self._set_active_profile(profile["id"])
            self._switch_profile_workspace(1)
            self.profile_setup_status.setText(
                "Сборка создана. Версия Minecraft и загрузчик закреплены. Установи сборку или добавь в неё контент."
            )
            self._notify("Сборка создана", f"«{values['name']}» · Minecraft {values['minecraft_version']} · "
                         f"{values['loader'].title()}. Параметры Minecraft и загрузчик закреплены.",
                         "success", 6500)
            self.create_profile_name_edit.clear()
        except ProfileError as exc:
            self.create_profile_status.setText(str(exc))
            self._notify("Не удалось создать сборку", str(exc), "error")

    def rename_profile(self):
        if not self._has_active_profile():
            return
        profile = self._active_profile()
        new_name, accepted = QInputDialog.getText(
            self, "Переименовать сборку", "Новое название сборки:",
            QLineEdit.Normal, profile.get("name", ""),
        )
        if not accepted:
            return
        new_name = " ".join(new_name.split()).strip()
        if not new_name:
            self._notify("Название не изменено", "Название сборки не может быть пустым.", "warning")
            return
        if any(item["id"] != profile["id"] and item["name"].casefold() == new_name.casefold()
               for item in self.profile_manager.all()):
            self._notify("Название занято", "Сборка с таким названием уже существует.", "warning")
            return
        try:
            self.profile_manager.update(profile["id"], name=new_name[:48])
            self._refresh_profiles()
            self._notify("Сборка переименована", new_name[:48], "success")
        except Exception as exc:
            self._notify("Не удалось переименовать сборку", str(exc), "error")

    def delete_profile(self):
        if not self._has_active_profile():
            return
        profile = self._active_profile()
        pending_for_profile = [task for task in self._mod_install_tasks.values()
                               if str(task.get("profile_id", "")) == str(profile.get("id", ""))]
        if pending_for_profile:
            self._notify(
                "Сборка используется загрузчиком",
                f"В этой сборке ещё устанавливаются дополнения ({len(pending_for_profile)} задач). "
                "Дождись завершения загрузок, затем повтори удаление.", "warning", 7000,
            )
            return
        from PyQt5.QtWidgets import QDialog, QDialogButtonBox
        dialog = QDialog(self)
        dialog.setWindowTitle("Удалить сборку")
        dialog.setModal(True)
        dialog.setMinimumWidth(390)
        box = QVBoxLayout(dialog)
        title = QLabel(f"Удалить сборку «{profile['name']}»?")
        title.setStyleSheet("font-size: 14pt; font-weight: 800;")
        body = QLabel("Сборка будет удалена из списка. Её моды, миры и файлы останутся на диске.")
        body.setWordWrap(True)
        body.setObjectName("Muted")
        box.addWidget(title)
        box.addWidget(body)
        buttons = QDialogButtonBox(QDialogButtonBox.Yes | QDialogButtonBox.No)
        buttons.button(QDialogButtonBox.Yes).setText("Удалить сборку")
        buttons.button(QDialogButtonBox.No).setText("Отмена")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        box.addWidget(buttons)
        dialog.setStyleSheet(self.styleSheet())
        if dialog.exec_() != QDialog.Accepted:
            return
        try:
            old_id = self.active_profile_id
            profiles_before = self.profile_manager.all()
            self.profile_manager.delete(old_id, delete_files=False)
            remaining = [item for item in profiles_before if item["id"] != old_id]
            self.active_profile_id = remaining[0]["id"] if remaining else ""
            self.settings.setValue("profiles/active", self.active_profile_id)
            self.settings.sync()
            self._refresh_profiles()
            self._refresh_profile_setup_controls()
            self._refresh_mod_list()
            self._notify("Сборка удалена из списка", "Файлы сохранены на диске.", "success")
        except ProfileError as exc:
            self._notify("Не удалось удалить сборку", str(exc), "error")

    def open_profile_folder(self):
        if not self._has_active_profile():
            self._notify("Сборка не выбрана", "Сначала создай свою сборку или выбери одну из списка.", "info")
            return
        self._open_folder(self._instance_dir())

    def _open_folder(self, path: Path):
        path.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
