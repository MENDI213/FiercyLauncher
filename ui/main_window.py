"""Главное окно FiercyLauncher: каркас, навигация, тема. Логика вынесена в ui/controllers/."""
from __future__ import annotations

import logging
from pathlib import Path

from PyQt5.QtCore import Qt, QSettings, QTimer
from PyQt5.QtGui import QColor, QIcon, QPixmap
from PyQt5.QtWidgets import (QApplication, QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QLabel, QMainWindow,
                             QSizeGrip, QSizePolicy, QVBoxLayout, QWidget)

from animations.transitions import TransitionStack
from config.appearance import AppearanceManager
from core.profile_manager import ProfileManager
from core.download_control import DownloadRateLimiter
from styles import theme_state as ui_theme
from ui.activity_drawer import ActivityDrawer
from ui.controllers.activity import ActivityMixin
from ui.controllers.city import CityMixin
from ui.controllers.game import GameMixin
from ui.controllers.imports import ImportsMixin
from ui.controllers.mods import ModsMixin
from ui.controllers.presence import PresenceMixin
from ui.controllers.profiles import ProfilesMixin
from ui.controllers.settings import SettingsMixin
from ui.controllers.shell import ShellMixin
from ui.controllers.updates import UpdatesMixin
from ui.helpers import PageHelpersMixin
from ui.pages.city import build_city_page, fill_generic_detail
from ui.pages.game import build_game_page
from ui.pages.mods import build_mods_page
from ui.pages.settings import build_settings_page
from ui.pages.updates import build_updates_page
from ui.title_bar import TitleBar
from utils.logging_setup import configure_logging
from utils.resources import asset
from widgets.buttons import FancyButton, IconButton, PlayButton
from widgets.hero import FloatingEmblem, HeroBanner
from widgets.nav import NavButton, NavIndicator, Sidebar
from widgets.progress import GlowProgressBar
from widgets.switch import SwitchCheckBox
from widgets.toast import ToastNotification
from widgets.wallpaper import WallpaperLabel
from widgets.window_controls import BellButton, BrandLogo, WindowControlButton

log = logging.getLogger("fiercy.ui")

NAV_ITEMS = (("Игра", "play"), ("Моды и сборки", "cube"), ("FiercyCity", "spark"),
             ("Настройки", "gear"), ("Обновления и логи", "refresh"))
PAGE_TITLES = [t for t, _ in NAV_ITEMS]


class LauncherWindow(PageHelpersMixin, PresenceMixin, GameMixin, ProfilesMixin, ModsMixin, ImportsMixin,
                     SettingsMixin, CityMixin, UpdatesMixin, ActivityMixin, ShellMixin, QMainWindow):

    # ═══════════════════════════════ инициализация ═══════════════════════════════
    def __init__(self):
        super().__init__()
        self.settings = QSettings("Fiercy", "FiercyLauncher")
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Window)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setAutoFillBackground(False)
        screen = QApplication.primaryScreen()
        available = screen.availableGeometry() if screen is not None else None
        sw = available.width() if available is not None else 1366
        sh = available.height() if available is not None else 768
        self.setMinimumSize(min(820, max(680, sw - 48)), min(540, max(460, sh - 48)))
        self.resize(min(max(1040, int(sw * 0.80)), min(1380, sw - 48)),
                    min(max(660, int(sh * 0.84)), min(900, sh - 48)))
        icon_path = asset("icon.ico")
        if icon_path.is_file():
            self.setWindowIcon(QIcon(str(icon_path)))

        stored_root = self.settings.value("game/directory", str(Path.home() / "FiercyLauncher"))
        self.game_root = Path(str(stored_root)).expanduser().resolve()
        self.game_root.mkdir(parents=True, exist_ok=True)
        configure_logging()
        self.profile_manager = ProfileManager(self.game_root)
        profiles = self.profile_manager.all()
        saved = str(self.settings.value("profiles/active", ""))
        self.active_profile_id = saved if self.profile_manager.get(saved) else (profiles[0]["id"] if profiles else "")
        self.catalog_profile_id = self.active_profile_id
        self._init_state()

        self.appearance_manager = AppearanceManager(self.settings)
        self.appearance_data = self.appearance_manager.load()
        self.appearance_palette = dict(self.appearance_data["palette"])
        self.appearance_geometry = dict(self.appearance_data["geometry"])
        ui_theme.set_theme(self.appearance_palette, self.appearance_geometry)  # палитра нужна до построения виджетов
        self._init_presence()
        self._build_ui()
        QTimer.singleShot(450, self.load_static_content)
        self.toast = ToastNotification(self)
        self._build_activity_drawer()
        self._refresh_notifications()
        self._refresh_activity_drawer()
        self._connect_settings_tracking()
        self.discord_check.toggled.connect(self._discord_toggled)
        self._configure_hotkeys()
        self._settings_committed = self._settings_snapshot()
        self.apply_theme()
        self._refresh_profiles()
        self._refresh_installed_versions()
        self.installed_combo.currentIndexChanged.connect(self._installed_selection_changed)
        self._update_hero()
        self._minecraft_process_timer = QTimer(self)
        self._minecraft_process_timer.setInterval(1400)
        self._minecraft_process_timer.timeout.connect(self._refresh_minecraft_process_state)
        self._minecraft_process_timer.start()
        self._refresh_minecraft_process_state()
        self.log_timer = QTimer(self)
        self.log_timer.timeout.connect(self._refresh_logs)
        self.log_timer.start(7000)
        QTimer.singleShot(250, self._startup)

    def _init_state(self) -> None:
        self.versions = []
        self.remote_launcher_config = {}
        self.remote_versions_config = {}
        self.maintenance_mode = False
        self.minimum_version_block = False
        self.workers = []
        for name in ("version_worker", "install_worker", "launch_worker", "release_worker", "download_worker",
                     "content_worker", "mod_search_worker", "mod_details_worker", "mod_install_worker",
                     "profile_loader_worker", "modpack_worker", "local_import_worker", "storage_worker",
                     "fiercyzombi_worker", "modrinth_details_page"):
            setattr(self, name, None)
        self._mod_install_queue = []
        self._mod_install_tasks = {}
        self._mod_install_active = {}
        self._mod_install_max_parallel = 4
        self.mod_image_workers = []
        self._mod_image_queue = []
        self._mod_image_active = 0
        self._mod_image_limit = 4
        self._mod_search_offset = 0
        self._mod_search_total = 0
        self._mod_search_filter_key = None
        self._mod_search_pending = False
        self._mod_install_project_type = "mod"
        self._pending_modpack_download = ""
        self._launch_button_in_use = None
        self._game_process_pid = 0
        self._game_process_create_time = None
        self._game_process_handle = None
        self._game_console_log_path = None
        self._game_diagnostic_instance_dir = None
        self._game_process_started_at = 0.0
        self._game_launch_started_at = 0.0
        self._game_diagnostic_pending_pid = 0
        self._last_minecraft_diagnostic = {}
        self._minecraft_running_pids = set()
        self._minecraft_running = False
        self._fiercyzombi_verify_active = False
        self._modpack_task_id = ""
        self._install_profile_id = None
        self._install_task_id = ""
        self._local_import_profile_id = None
        self._modpack_profile_id = None
        self._mod_install_profile_id = None
        self.fiercyzombi_task_id = ""
        self.fiercyzombi_profile_id = ""
        self._fiercyzombi_launch_after_sync = None
        self._fiercyzombi_reset_active = False
        self._fiercyzombi_full_reset_active = False
        self._fiercyzombi_status_message = ""
        self._settings_dirty = False
        self._settings_committed = None
        self._settings_tracking_ready = False
        self._banner_pixmap = QPixmap()
        self._effective_density = None
        self._download_tasks = {}
        self._download_task_workers = {}
        self.download_rate_limiter = DownloadRateLimiter(self.settings.value("downloads/max_speed_mbps", 0, type=int))
        self._activity_refresh_timer = QTimer(self)
        self._activity_refresh_timer.setSingleShot(True)
        self._activity_refresh_timer.setInterval(280)
        self._activity_refresh_timer.timeout.connect(self._refresh_activity_drawer)
        self._notifications = self._load_notification_history()
        self._notification_filters = self._load_notification_filters()
        self._update_archive = ""
        self._update_task_id = ""
        self._allow_update_close = False
        self._page_animation = None
        self._navigation_history = []
        self._forward_history = []
        self._hotkey_shortcuts = []
        self._hotkey_filter_installed = False
        self._hotkey_actions = {}

    def _build_activity_drawer(self) -> None:
        d = self.activity_drawer = ActivityDrawer(self.window_root, speed_limit_mbps=self.download_rate_limiter.limit_mbps,
                                                  filters=self._notification_filters)
        d.pauseRequested.connect(self.pause_download_task)
        d.resumeRequested.connect(self.resume_download_task)
        d.cancelRequested.connect(self.cancel_download_task)
        d.removeRequested.connect(self.remove_download_task)
        d.speedLimitChanged.connect(self._set_download_speed_limit)
        d.notificationRead.connect(self._mark_notification_read)
        d.filtersChanged.connect(self._set_notification_filters)
        d.clearAllRequested.connect(self._clear_all_notifications)
        d.closeRequested.connect(d.hide)

    # ═══════════════════════════════ каркас ═══════════════════════════════
    def _build_ui(self) -> None:
        root = QWidget()
        root.setObjectName("WindowRoot")
        root.setAttribute(Qt.WA_StyledBackground, True)
        root.setAttribute(Qt.WA_OpaquePaintEvent, False)
        root.setAutoFillBackground(False)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(14, 14, 14, 14)
        outer.setSpacing(0)
        self.window_root = root
        self.wallpaper_label = WallpaperLabel(root)
        self.wallpaper_label.setGeometry(root.rect())
        self.wallpaper_label.lower()
        self.title_bar = TitleBar(self)
        outer.addWidget(self.title_bar)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        outer.addLayout(body, 1)

        sidebar = Sidebar()
        sidebar.setObjectName("Sidebar")
        self.sidebar = sidebar
        sidebar.setFixedWidth(self._sidebar_width(self.width()))
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(12, 16, 12, 14)
        side.setSpacing(5)
        self.nav_kicker = QLabel("РАЗДЕЛЫ")
        self.nav_kicker.setObjectName("NavSection")
        side.addWidget(self.nav_kicker)
        self.nav_indicator = NavIndicator(sidebar)
        self.nav_buttons = []
        for title, icon in NAV_ITEMS:
            button = NavButton(title, icon)
            button.clicked.connect(lambda _c=False, idx=len(self.nav_buttons): self.navigate(idx))
            self.nav_buttons.append(button)
            side.addWidget(button)
        sidebar.resized.connect(self._position_nav_indicator)
        side.addStretch(1)
        self.downloads_button = NavButton("Загрузки", "download")
        self.downloads_button.setToolTip("Открыть общий центр загрузок")
        self.downloads_button.clicked.connect(self.toggle_downloads)
        side.addWidget(self.downloads_button)
        body.addWidget(sidebar)

        content = QWidget()
        self.content_layout = QVBoxLayout(content)
        self.content_layout.setContentsMargins(16, 14, 16, 10)
        self.content_layout.setSpacing(10)
        body.addWidget(content, 1)
        self.stack = TransitionStack()
        self.content_layout.addWidget(self.stack, 1)
        for builder in (build_game_page, build_mods_page, build_city_page, build_settings_page, build_updates_page):
            self.stack.addWidget(builder(self))
        # Длинные тексты ошибок (например, URL без пробелов) не должны раздвигать окно.
        for name in ("install_status", "update_status", "mod_status_label", "profile_setup_status",
                     "create_profile_status", "fiercyzombi_status", "profile_summary_label", "profile_folder_label",
                     "resolved_root_label", "catalog_target_hint", "background_image_label",
                     "fiercyzombi_folder_label", "mod_count_label", "discord_status_label", "hero_subtitle"):
            label = getattr(self, name, None)
            if label is not None:
                label.setWordWrap(True)
                label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
                label.setMinimumWidth(0)
        count = getattr(self.mod_catalog_widget, "count_label", None)
        if count is not None:
            count.setWordWrap(True)
            count.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.settings_page_index = 3
        self.settings_page_widget = self.stack.widget(self.settings_page_index)
        grip = QHBoxLayout()
        grip.addStretch(1)
        grip.addWidget(QSizeGrip(root))
        self.content_layout.addLayout(grip)
        self.setCentralWidget(root)
        self.navigate(0, remember=False)

    def _sidebar_width(self, width: int) -> int:
        configured = int(self.appearance_geometry.get("sidebar_width", 230))
        if width < 900:
            return 76  # компактная рейка только с иконками
        return min(configured, max(176, min(236, round(width * 0.2))))

    def _apply_sidebar_mode(self) -> None:
        compact = self.width() < 900
        self.sidebar.setFixedWidth(self._sidebar_width(self.width()))
        for b in [*self.nav_buttons, self.downloads_button]:
            b.set_compact(compact)
        self.nav_kicker.setVisible(not compact)
        self._position_nav_indicator()

    # ═══════════════════════════════ навигация ═══════════════════════════════
    def _set_active_navigation(self, index: int) -> None:
        for i, button in enumerate(self.nav_buttons):
            button.set_active(i == index)
        self._position_nav_indicator()

    def _position_nav_indicator(self) -> None:
        buttons = self.nav_buttons
        if not buttons or not hasattr(self, "stack"):
            return
        index = self.stack.currentIndex()
        if 0 <= index < len(buttons):
            self.nav_indicator.move_to(buttons[index].geometry(), animate=True)

    def navigate(self, index: int, remember: bool = True) -> None:
        if index < 0 or index >= self.stack.count():
            return
        current = self.stack.currentIndex()
        if current == self.settings_page_index and index != current and self._settings_dirty:
            self._notify("Настройки ещё не сохранены",
                         "Сначала нажми «Сохранить все настройки». Пока изменения не сохранены, выйти из этого раздела нельзя.",
                         "warning", 6500)
            return
        if current != index and remember:
            self._navigation_history.append(current)
            self._navigation_history = self._navigation_history[-40:]
            self._forward_history.clear()
        self.stack.setCurrentIndex(index)
        self._set_active_navigation(index)
        if index == 1:
            self._refresh_mod_list()
            if self.profile_workspace.currentIndex() == 0:
                self.search_mods()
        elif index == 4:
            self._refresh_logs()
        self._presence_call("set_page", index)

    # ═══════════════════════════════ тема ═══════════════════════════════
    def apply_theme(self) -> None:
        try:
            data = {"mode": str(self.theme_combo.currentData() or "custom") if hasattr(self, "theme_combo") else "dark",
                    "palette": dict(self.appearance_palette), "geometry": dict(self.appearance_geometry)}
            effective = dict(self.appearance_geometry)
            width = max(1, self.width())
            responsive = 100 if width >= 1240 else (92 if width >= 1020 else (86 if width >= 850 else 80))
            effective["density"] = min(int(effective.get("density", 100)), responsive)
            data["geometry"] = effective
            ui_theme.set_theme(data["palette"], effective)
            self.setStyleSheet(self.appearance_manager.stylesheet(data))
            self._effective_density = effective["density"]
            if hasattr(self, "sidebar"):
                self._apply_sidebar_mode()
            if hasattr(self, "content_layout"):
                margin = 10 if width < 900 else (14 if width < 1100 else 20)
                self.content_layout.setContentsMargins(margin, 12, margin, 9)
            if hasattr(self, "title_bar"):
                self.title_bar.setFixedHeight(int(self.appearance_geometry.get("titlebar_height", 66)))
            self._update_card_shadows()
            self._repaint_custom_widgets()
            self._refresh_appearance_color_buttons()
            self._refresh_background_image_preview()
            if hasattr(self, "toast") and self.toast.isVisible():
                self.toast.reposition()
        except Exception:
            log.exception("Не удалось применить пользовательскую тему")

    def _repaint_custom_widgets(self) -> None:
        for cls in (FancyButton, PlayButton, IconButton, NavButton, GlowProgressBar, SwitchCheckBox,
                    HeroBanner, FloatingEmblem, WindowControlButton, BellButton, BrandLogo):
            for widget in self.findChildren(cls):
                widget.update()
        self.nav_indicator.update()
        if hasattr(self, "workspace_switch"):
            for w in (self.workspace_switch, self.detail_switch, self.log_switch, self.graphics_preset_seg):
                w.update()

    def _update_card_shadows(self) -> None:
        strength = max(0, min(50, int(self.appearance_geometry.get("shadow_strength", 20))))
        enabled = bool(self.appearance_geometry.get("shadows", False)) and strength > 0 \
            and not bool(self.appearance_geometry.get("low_effects", True))
        for frame in self.findChildren(QFrame):
            if frame.objectName() not in ("Card", "HeroCard"):
                continue
            effect = frame.graphicsEffect()
            if enabled:
                if not isinstance(effect, QGraphicsDropShadowEffect):
                    effect = QGraphicsDropShadowEffect(frame)
                    frame.setGraphicsEffect(effect)
                hero = frame.objectName() == "HeroCard"
                effect.setBlurRadius((14 if hero else 9) + strength * 0.3)
                effect.setOffset(0, (3 if hero else 2) + strength * 0.05)
                effect.setColor(QColor(0, 0, 0, int(strength * (1.4 if hero else 1.0))))
            elif isinstance(effect, QGraphicsDropShadowEffect):
                frame.setGraphicsEffect(None)

    def _set_status(self, text: str) -> None:
        self.title_bar.set_status(text)

    def _startup(self) -> None:
        self.load_versions()

    # ═══════════════════════════════ Игра: сводка ═══════════════════════════════
    def _installed_selection_changed(self, *_a) -> None:
        self._update_hero()
        self._presence_call("selecting_version", self.installed_combo.currentText().replace("Minecraft ", ""))

    def _update_hero(self) -> None:
        if not hasattr(self, "hero_title"):
            return
        data = self.installed_combo.currentData()
        title, version, loader = self.installed_combo.currentText() or "Выбери сборку", "—", "VANILLA"
        if isinstance(data, dict) and data.get("kind") == "profile":
            profile = self.profile_manager.get(str(data.get("profile_id", ""))) or {}
            version = str(profile.get("minecraft_version") or "—")
            loader = str(profile.get("loader", "vanilla")).upper()
        elif isinstance(data, dict):
            version = str(data.get("version_id", "—"))
        self.hero_title.setText(title)
        self.hero_subtitle.setText("" if data else "Установи версию ниже или создай сборку.")
        self.hero_chip_version.setText(version)
        self.hero_chip_loader.setText(loader)
        self.hero_chip_ram.setText(f"{self.ram_slider.value()} ГБ RAM" if hasattr(self, "ram_slider") else "RAM")
        self.tile_profiles.set_value(str(len(self.profile_manager.all())))
        self.tile_ram.set_value(f"{self.ram_slider.value()} ГБ" if hasattr(self, "ram_slider") else "—")

    def _refresh_play_buttons(self) -> None:
        super()._refresh_play_buttons()
        if hasattr(self, "tile_state"):
            if self._minecraft_running:
                state = "В игре"
            elif self.launch_worker and self.launch_worker.isRunning():
                state = "Запуск…"
            elif self.maintenance_mode or self.minimum_version_block:
                state = "Недоступно"
            else:
                state = "Готов"
            self.tile_state.set_value(state)
            self._update_hero()

    # ═══════════════════════════════ Дискорд-хуки ═══════════════════════════════
    def _start_launch(self, version_id, game_root, instance_dir, account, button):
        pack = self._selected_pack_name(version_id)
        self._last_launch_info = (str(version_id), pack)
        self._presence_call("launching", str(version_id), pack)
        return super()._start_launch(version_id, game_root, instance_dir, account, button)

    def _refresh_minecraft_process_state(self) -> None:
        was = bool(self._minecraft_running)
        super()._refresh_minecraft_process_state()
        now = bool(self._minecraft_running)
        if now and not was:
            version, pack = getattr(self, "_last_launch_info", ("", ""))
            self._presence_call("in_game", version, pack)
        elif was and not now:
            self._presence_call("game_closed")

    # ═══════════════════════════════ «Моды и сборки» ═══════════════════════════════
    def _switch_profile_workspace(self, index: int, search: bool = True) -> None:
        if not hasattr(self, "profile_workspace"):
            return
        self.workspace_switch.setCurrent(index, emit=False)
        self.profile_workspace.setCurrentIndex(index)

    def _sync_profile_row_selection(self, *_a) -> None:
        lst = getattr(self, "profiles_list", None)
        if lst is None:
            return
        current = lst.currentItem()
        for i in range(lst.count()):
            item = lst.item(i)
            row = lst.itemWidget(item)
            if row is not None and hasattr(row, "set_selected"):
                row.set_selected(item is current)

    # ═══════════════════════════════ «FiercyCity» ═══════════════════════════════
    def _show_fiercycity_build(self, build_id: str) -> None:
        if build_id == "fiercyzombi":
            self.city_workspace_stack.setCurrentIndex(1)
            return
        fill_generic_detail(self, build_id)
        self.city_workspace_stack.setCurrentIndex(2)

    # ═══════════════════════════════ «Настройки» ═══════════════════════════════
    def _filter_settings_cards(self, text: str) -> None:
        query = " ".join(str(text or "").casefold().split())
        found = [False] * self.settings_tabs.count()
        for card, tab, keywords in self._settings_search_targets:
            hit = not query or query in keywords or query in (card.title_label.text().casefold()
                                                              if hasattr(card, "title_label") else "")
            card.setVisible(hit)
            if hit and tab < len(found):
                found[tab] = True
        for i, label in enumerate(self._settings_search_empty):
            label.setVisible(bool(query) and i < len(found) and not found[i])
        if query:
            target = next((i for i, ok in enumerate(found) if ok), None)
            if target is not None and target != self.settings_tabs.currentIndex():
                self.settings_tabs.setCurrentIndex(target)

    def _settings_changed(self, *args) -> None:
        super()._settings_changed(*args)
        bar = getattr(self, "settings_save_bar", None)
        if bar is not None:
            bar.setProperty("dirty", bool(self._settings_dirty))
            bar.style().unpolish(bar)
            bar.style().polish(bar)

    # ═══════════════════════════════ окно ═══════════════════════════════
    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        width = event.size().width()
        if hasattr(self, "sidebar"):
            self._apply_sidebar_mode()
        if hasattr(self, "appearance_manager"):
            bp = 0 if width >= 1240 else (1 if width >= 1020 else (2 if width >= 900 else (3 if width >= 850 else 4)))
            if getattr(self, "_responsive_breakpoint", None) != bp:
                self._responsive_breakpoint = bp
                # Повторное применение QSS дорогое: откладываем, пока пользователь тянет окно.
                if not hasattr(self, "_theme_debounce"):
                    self._theme_debounce = QTimer(self)
                    self._theme_debounce.setSingleShot(True)
                    self._theme_debounce.setInterval(140)
                    self._theme_debounce.timeout.connect(self.apply_theme)
                self._theme_debounce.start()
        if hasattr(self, "wallpaper_label"):
            self.wallpaper_label.update_parent_geometry()
        details = getattr(self, "modrinth_details_page", None)
        if details is not None:
            details.update_preview_geometry()
        if hasattr(self, "activity_drawer") and self.activity_drawer.isVisible():
            self._position_activity_drawer()
        if hasattr(self, "toast") and self.toast.isVisible():
            self.toast.reposition()

    def closeEvent(self, event) -> None:
        super().closeEvent(event)
        if event.isAccepted():
            try:
                self.presence.stop()
            except Exception:
                log.debug("Discord RPC: остановка не удалась", exc_info=True)
