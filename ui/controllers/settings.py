from __future__ import annotations


import logging
import sys
from pathlib import Path

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor, QKeySequence
from PyQt5.QtWidgets import (
    QWidget, QLabel, QComboBox, QLineEdit, QSpinBox, QCheckBox, QFileDialog,
    QColorDialog, QSlider,
)

from utils.logging_setup import configure_logging
from core.profile_manager import ProfileManager
from config.appearance import PRESETS, COLOR_LABELS
from utils.path_utils import resolve_launcher_root, selected_base_from_root
from core.storage_worker import StorageMigrationWorker

log = logging.getLogger("fiercy.ui")



class SettingsMixin:
    """Логика раздела «settings» (вынесена из прежнего монолитного LauncherWindow)."""

    def _settings_snapshot(self) -> dict:
        appearance = {
            "mode": str(self.theme_combo.currentData() or "custom") if hasattr(self, "theme_combo") else "dark",
            "palette": dict(self.appearance_palette),
            "geometry": self._collect_appearance_geometry() if hasattr(self, "appearance_sliders") else dict(
                self.appearance_geometry),
        }
        return {
            "directory": self.game_dir_edit.text().strip() if hasattr(self, "game_dir_edit") else str(self.game_root),
            "java_path": self.java_edit.text().strip() if hasattr(self, "java_edit") else "",
            "ram": self.ram_slider.value() if hasattr(self, "ram_slider") else int(self.settings.value("game/ram", 4)),
            "auto_java": self.auto_java_check.isChecked() if hasattr(self, "auto_java_check") else True,
            "jvm_arguments": self.jvm_edit.text().strip() if hasattr(self, "jvm_edit") else "",
            "auto_update": self.auto_update_check.isChecked() if hasattr(self, "auto_update_check") else True,
            "show_snapshots": self.show_snapshots_check.isChecked() if hasattr(self, "show_snapshots_check") else False,
            "minecraft_options": {
                "render_distance": self.render_distance_spin.value() if hasattr(self, "render_distance_spin") else 12,
                "simulation_distance": self.simulation_distance_spin.value() if hasattr(self, "simulation_distance_spin") else 8,
                "max_fps": self.max_fps_spin.value() if hasattr(self, "max_fps_spin") else 120,
                "graphics_mode": str(self.graphics_mode_combo.currentData() or "1") if hasattr(self, "graphics_mode_combo") else "1",
                "particles": str(self.particles_combo.currentData() or "0") if hasattr(self, "particles_combo") else "0",
                "clouds": str(self.clouds_combo.currentData() or "1") if hasattr(self, "clouds_combo") else "1",
                "vsync": self.vsync_check.isChecked() if hasattr(self, "vsync_check") else True,
            },
            "hotkeys_enabled": self.hotkeys_enabled_check.isChecked() if hasattr(self, "hotkeys_enabled_check") else self.settings.value("hotkeys/enabled", True, type=bool),
            "hotkeys_advanced": self.advanced_hotkeys_check.isChecked() if hasattr(self, "advanced_hotkeys_check") else self.settings.value("hotkeys/advanced", False, type=bool),
            "hotkey_bindings": {key: editor.keySequence().toString(QKeySequence.PortableText)
                                for key, editor in getattr(self, "hotkey_edits", {}).items()},
            "appearance": appearance,
        }

    def _connect_settings_tracking(self):
        page = getattr(self, "settings_page_widget", None)
        if page is None:
            return
        # Типизированный поиск: не создаём обёртки для внутренних служебных виджетов Qt
        # (встроенные QLineEdit у QSpinBox/QComboBox/QKeySequenceEdit), на которых
        # PyQt5 изредка падает при сборке мусора.
        def tracked(cls):
            return [w for w in page.findChildren(cls)
                    if not w.property("settingsTransient") and not w.objectName().startswith("qt_")]

        for widget in tracked(QLineEdit):
            widget.textChanged.connect(self._settings_changed)
        for widget in tracked(QSpinBox):
            widget.valueChanged.connect(self._settings_changed)
        for widget in tracked(QSlider):
            widget.valueChanged.connect(self._settings_changed)
        for widget in tracked(QCheckBox):
            widget.toggled.connect(self._settings_changed)
        for widget in tracked(QComboBox):
            widget.currentIndexChanged.connect(self._settings_changed)
        self._settings_tracking_ready = True

    def _settings_changed(self, *_args):
        if not self._settings_tracking_ready or self._settings_committed is None:
            return
        try:
            self._settings_dirty = self._settings_snapshot() != self._settings_committed
        except Exception:
            self._settings_dirty = True
        if hasattr(self, "settings_dirty_label"):
            if self._settings_dirty:
                self.settings_dirty_label.setText("● Есть несохранённые изменения — сохранение обязательно")
                self.settings_dirty_label.setProperty("dirty", True)
            else:
                self.settings_dirty_label.setText("Все настройки сохранены")
                self.settings_dirty_label.setProperty("dirty", False)
            self.settings_dirty_label.style().unpolish(self.settings_dirty_label)
            self.settings_dirty_label.style().polish(self.settings_dirty_label)

    def _update_ram_label(self, gigabytes: int):
        value = int(gigabytes)
        if hasattr(self, "ram_value_label"):
            self.ram_value_label.setText(f"{value} ГБ  ·  {value * 1024} МБ")
        for preset_value, preset_button in getattr(self, "ram_preset_buttons", {}).items():
            preset_button.setChecked(int(preset_value) == value)

    def _active_options_path(self) -> Path:
        profile = self._active_profile() if hasattr(self, "profile_manager") else {}
        if profile and profile.get("id"):
            return self.profile_manager.instance_dir(str(profile["id"])) / "options.txt"
        return self.game_root / "options.txt"

    def _load_minecraft_options(self) -> None:
        if not hasattr(self, "render_distance_spin"):
            return
        options_path = self._active_options_path()
        values = {}
        try:
            if options_path.is_file():
                for line in options_path.read_text(encoding="utf-8", errors="replace").splitlines():
                    if ":" in line:
                        key, value = line.split(":", 1)
                        values[key.strip()] = value.strip()
        except OSError:
            log.exception("Не удалось прочитать Minecraft options.txt: %s", options_path)
        defaults = {
            "renderDistance": "12", "simulationDistance": "8", "maxFps": "120",
            "graphicsMode": "1", "particles": "0", "clouds": "1", "enableVsync": "true",
        }
        values = {**defaults, **values}
        controls = [
            self.render_distance_spin, self.simulation_distance_spin, self.max_fps_spin,
            self.graphics_mode_combo, self.particles_combo, self.clouds_combo, self.vsync_check,
        ]
        for control in controls:
            control.blockSignals(True)
        try:
            self.render_distance_spin.setValue(max(2, min(32, int(values.get("renderDistance", 12)))))
            self.simulation_distance_spin.setValue(max(2, min(32, int(values.get("simulationDistance", 8)))))
            self.max_fps_spin.setValue(max(30, min(260, int(values.get("maxFps", 120)))))
            self._set_combo_value(self.graphics_mode_combo, str(values.get("graphicsMode", "1")))
            self._set_combo_value(self.particles_combo, str(values.get("particles", "0")))
            self._set_combo_value(self.clouds_combo, str(values.get("clouds", "1")))
            self.vsync_check.setChecked(str(values.get("enableVsync", "true")).casefold() in {"true", "1", "on"})
        except (TypeError, ValueError):
            log.warning("В options.txt есть некорректные значения графики: %s", options_path)
        finally:
            for control in controls:
                control.blockSignals(False)

    def _save_minecraft_options(self) -> None:
        if not hasattr(self, "render_distance_spin"):
            return
        options_path = self._active_options_path()
        updates = {
            "renderDistance": str(self.render_distance_spin.value()),
            "simulationDistance": str(self.simulation_distance_spin.value()),
            "maxFps": str(self.max_fps_spin.value()),
            "graphicsMode": str(self.graphics_mode_combo.currentData() or "1"),
            "particles": str(self.particles_combo.currentData() or "0"),
            "clouds": str(self.clouds_combo.currentData() or "1"),
            "enableVsync": "true" if self.vsync_check.isChecked() else "false",
        }
        existing_lines = []
        if options_path.is_file():
            try:
                existing_lines = options_path.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError as exc:
                raise RuntimeError(f"Не удалось прочитать {options_path}: {exc}") from exc
            backup = options_path.with_name("options.txt.fiercy-backup")
            if not backup.exists():
                try:
                    import shutil
                    shutil.copy2(options_path, backup)
                except OSError:
                    log.warning("Не удалось создать резервную копию options.txt", exc_info=True)
        output = []
        written = set()
        for line in existing_lines:
            if ":" not in line:
                output.append(line)
                continue
            key, _value = line.split(":", 1)
            key = key.strip()
            if key in updates:
                if key not in written:
                    output.append(f"{key}:{updates[key]}")
                    written.add(key)
            else:
                output.append(line)
        for key, value in updates.items():
            if key not in written:
                output.append(f"{key}:{value}")
        options_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = options_path.with_name(options_path.name + ".fiercy-tmp")
        temporary.write_text("\n".join(output) + "\n", encoding="utf-8")
        temporary.replace(options_path)

    def _apply_graphics_preset(self, index: int) -> None:
        preset = str(self.graphics_preset_combo.itemData(index) or "balanced")
        values = {
            "performance": {"render": 8, "simulation": 6, "fps": 144, "graphics": "0", "particles": "2", "clouds": "0", "vsync": False},
            "balanced": {"render": 12, "simulation": 8, "fps": 120, "graphics": "1", "particles": "0", "clouds": "1", "vsync": True},
            "quality": {"render": 18, "simulation": 12, "fps": 260, "graphics": "2", "particles": "0", "clouds": "2", "vsync": True},
        }.get(preset)
        if not values:
            return
        for control in (self.render_distance_spin, self.simulation_distance_spin, self.max_fps_spin,
                        self.graphics_mode_combo, self.particles_combo, self.clouds_combo, self.vsync_check):
            control.blockSignals(True)
        try:
            self.render_distance_spin.setValue(values["render"])
            self.simulation_distance_spin.setValue(values["simulation"])
            self.max_fps_spin.setValue(values["fps"])
            self._set_combo_value(self.graphics_mode_combo, values["graphics"])
            self._set_combo_value(self.particles_combo, values["particles"])
            self._set_combo_value(self.clouds_combo, values["clouds"])
            self.vsync_check.setChecked(values["vsync"])
        finally:
            for control in (self.render_distance_spin, self.simulation_distance_spin, self.max_fps_spin,
                            self.graphics_mode_combo, self.particles_combo, self.clouds_combo, self.vsync_check):
                control.blockSignals(False)
        self._settings_changed()

    def _refresh_appearance_color_buttons(self):
        for key, button in getattr(self, "appearance_color_buttons", {}).items():
            color = self.appearance_palette.get(key, "#000000")
            button.setText(color.upper())
            button.setStyleSheet(
                f"QPushButton#ColorButton {{ background: {color}; color: {'#111111' if QColor(color).lightness() > 150 else '#FFFFFF'}; }}"
            )

    def _choose_appearance_color(self, key: str):
        initial = QColor(self.appearance_palette.get(key, "#FFFFFF"))
        selected = QColorDialog.getColor(initial, self, f"Цвет: {COLOR_LABELS.get(key, key)}")
        if selected.isValid():
            self.appearance_palette[key] = selected.name()
            self.theme_combo.setCurrentIndex(max(0, self.theme_combo.findData("custom")))
            self._refresh_appearance_color_buttons()
            self._appearance_adjusted()

    def _appearance_preset_changed(self, index: int):
        mode = str(self.theme_combo.itemData(index) or "dark")
        if mode in PRESETS:
            self.appearance_palette = dict(PRESETS[mode])
            self._refresh_appearance_color_buttons()
            self._appearance_adjusted()
        else:
            self._appearance_adjusted()

    def _appearance_slider_changed(self, key: str, value: int, output: QLabel):
        # While dragging, update only the lightweight model and value label.
        # Full stylesheet regeneration and settings diff run once on sliderReleased.
        self.appearance_geometry[key] = int(value)
        output.setText(str(value))

    def _collect_appearance_geometry(self) -> dict:
        geometry = dict(self.appearance_geometry)
        geometry["gradients"] = self.gradient_check.isChecked()
        geometry["background_gradient"] = self.background_gradient_check.isChecked()
        geometry["shadows"] = self.shadows_check.isChecked()
        geometry["low_effects"] = self.low_effects_check.isChecked()
        geometry["font_family"] = self.font_combo.currentText()
        for key, slider in self.appearance_sliders.items():
            geometry[key] = slider.value()
        return geometry

    def _appearance_adjusted(self, *_args):
        self.appearance_geometry = self._collect_appearance_geometry()
        self.apply_theme()
        self._settings_changed()

    def _reset_appearance(self):
        self.appearance_palette = dict(PRESETS["dark"])
        self.appearance_geometry = dict(self.appearance_manager.load()["geometry"])
        self.appearance_geometry["background_image"] = ""
        for key, slider in self.appearance_sliders.items():
            slider.setValue(int(self.appearance_geometry[key]))
        self.gradient_check.setChecked(True)
        self.background_gradient_check.setChecked(True)
        self.shadows_check.setChecked(False)
        self.low_effects_check.setChecked(True)
        self.theme_combo.setCurrentIndex(self.theme_combo.findData("dark"))
        if hasattr(self, "font_combo"):
            font_index = self.font_combo.findText("Segoe UI", Qt.MatchFixedString)
            if font_index >= 0:
                self.font_combo.setCurrentIndex(font_index)
        self._refresh_background_image_preview()
        self._refresh_appearance_color_buttons()
        self._appearance_adjusted()
        self._notify("Оформление сброшено", "Возвращена стандартная тёмная тема Fiercy.", "success")

    def choose_background_image(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Выбрать фоновое изображение", str(Path.home()),
            "Изображения (*.png *.jpg *.jpeg *.webp *.bmp);;Все файлы (*.*)",
        )
        if not path:
            return
        resolved = str(Path(path).expanduser().resolve())
        if not self.wallpaper_label.set_image(resolved):
            self._notify("Не удалось открыть изображение",
                         "Выбери корректный файл PNG, JPG, WEBP или BMP.", "warning")
            return
        self.appearance_geometry["background_image"] = resolved
        self._refresh_background_image_preview()
        self._appearance_adjusted()

    def clear_background_image(self):
        self.appearance_geometry["background_image"] = ""
        self.wallpaper_label.clear_image()
        self._refresh_background_image_preview()
        self._appearance_adjusted()

    def _refresh_background_image_preview(self):
        path = str(self.appearance_geometry.get("background_image", "") or "").strip()
        theme = str(self.theme_combo.currentData() or "dark") if hasattr(self, "theme_combo") else "dark"
        self.wallpaper_label.set_overlay_alpha(35 if theme == "light" else 105)
        self.wallpaper_label.set_corner_radius(int(self.appearance_geometry.get("window_radius", 22)))
        if path and Path(path).is_file() and self.wallpaper_label.set_image(path):
            self.background_image_label.setText(Path(path).name)
            return
        self.background_image_label.setText("Стандартный фон Fiercy")
        self.wallpaper_label.clear_image()

    def _commit_settings(self, new_root: Path):
        old_root = self.game_root.resolve()
        try:
            new_root.mkdir(parents=True, exist_ok=True)
            self.settings.setValue("game/directory", str(new_root))
            self.settings.setValue("launcher/storage_directory", str(new_root))
            self.settings.setValue("game/java_path", self.java_edit.text().strip())
            self.settings.setValue("game/ram", self.ram_slider.value())
            self.settings.setValue("game/auto_java", self.auto_java_check.isChecked())
            self.settings.setValue("game/jvm_arguments", self.jvm_edit.text().strip())
            self.settings.setValue("updates/auto_install", self.auto_update_check.isChecked())
            self.settings.setValue("versions/show_snapshots", self.show_snapshots_check.isChecked())
            self.settings.setValue("hotkeys/enabled", self.hotkeys_enabled_check.isChecked())
            self.settings.setValue("hotkeys/advanced", self.advanced_hotkeys_check.isChecked())
            for key, editor in self.hotkey_edits.items():
                self.settings.setValue(f"hotkeys/{key}", editor.keySequence().toString(QKeySequence.PortableText))
            self.settings.setValue("profile/nickname", self.nickname_edit.text().strip())
            self.appearance_geometry = self._collect_appearance_geometry()
            mode = str(self.theme_combo.currentData() or "custom")
            self.appearance_manager.save(mode, self.appearance_palette, self.appearance_geometry)
            self.settings.sync()
            configure_logging()

            if new_root != old_root:
                previous_profile_id = self.active_profile_id
                self.game_root = new_root
                self.profile_manager = ProfileManager(self.game_root)
                profiles = self.profile_manager.all()
                self.active_profile_id = (previous_profile_id if self.profile_manager.get(previous_profile_id)
                                          else (profiles[0]["id"] if profiles else ""))
                self.settings.setValue("profiles/active", self.active_profile_id)
                self.settings.sync()
                self._refresh_profiles()
                self._refresh_installed_versions()
            self._save_minecraft_options()

            self.resolved_root_label.setText(f"Используется: {self.game_root}")
            self.apply_theme()
            self._settings_committed = self._settings_snapshot()
            self._settings_dirty = False
            self._settings_changed()
            self._set_status("настройки сохранены")
            if new_root != old_root and self._install_launcher_copy_if_needed(new_root):
                return
            self._notify("Настройки сохранены",
                         f"Папка игровых данных: {self.game_root}\nОформление и параметры Java сохранены.", "success")
        except Exception as exc:
            log.exception("Не удалось сохранить настройки")
            self._notify("Ошибка сохранения настроек", str(exc), "error", 7500)

    def save_settings(self):
        if self.storage_worker and self.storage_worker.isRunning():
            self._notify("Перенос уже выполняется", "Дождись окончания копирования игровых данных.", "info")
            return
        selected_text = self.game_dir_edit.text().strip()
        if not selected_text:
            self._notify("Не указана папка", "Выбери место, внутри которого будет создана FiercyLauncher.", "warning")
            return
        try:
            selected_base = Path(selected_text).expanduser()
            current_base = selected_base_from_root(self.game_root)
            new_root = self.game_root if selected_base.resolve() == current_base.resolve() else resolve_launcher_root(
                selected_base)
            if new_root.resolve() == self.game_root.resolve():
                self._commit_settings(new_root.resolve())
                return

            application_root = ""
            if getattr(sys, "frozen", False):
                source_app = Path(sys.executable).resolve().parent
                if source_app != new_root.resolve():
                    application_root = str(source_app)
            self.save_settings_button.setEnabled(False)
            self.settings_dirty_label.setText("Подготовка переноса… Не закрывай лаунчер.")
            self._set_status("перенос файлов в новую папку")
            self.storage_worker = StorageMigrationWorker(
                str(self.game_root), str(new_root), application_root, self,
            )
            self.storage_worker.progress.connect(self._storage_migration_progress)
            self.storage_worker.completed.connect(self._storage_migration_completed)
            self.storage_worker.failed.connect(self._storage_migration_failed)
            self.storage_worker.start()
        except Exception as exc:
            log.exception("Не удалось подготовить перенос игровых данных")
            self._notify("Ошибка сохранения настроек", str(exc), "error", 7500)

    # ── Ключ CurseForge ──────────────────────────────────────────────────────
    def _refresh_curseforge_key_status(self) -> None:
        from config import api_keys as secrets
        key = secrets.curseforge_api_key()
        proxy = secrets.curseforge_proxy()
        self.curseforge_key_status.setText(
            "Работает через прокси Fiercy." if proxy else (f"Ключ найден ({secrets.mask(key)})." if key else "Ключ не задан."))

    def _save_curseforge_key(self) -> None:
        from config import api_keys as secrets
        value = self.curseforge_key_edit.text().strip()
        if not secrets.valid_key(value):
            self._notify("Неверный формат ключа", "Скопируй ключ целиком из консоли CurseForge.", "warning")
            return
        if secrets.store_curseforge_api_key(value):
            self.curseforge_key_edit.clear()
            self._notify("Ключ сохранён", "Он хранится в системном хранилище Windows.", "success")
        else:
            self._notify("Не удалось сохранить ключ", "Системное хранилище недоступно.", "error")
        self._refresh_curseforge_key_status()
