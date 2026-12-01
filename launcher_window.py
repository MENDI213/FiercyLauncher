from __future__ import annotations

import json

import hashlib
import logging
import os
import re
import shutil
import subprocess
import sys
import uuid
import zipfile
import time
import tempfile
import psutil
from pathlib import Path, PurePosixPath

from packaging.version import InvalidVersion, Version
import minecraft_launcher_lib as mll
from PyQt5.QtCore import Qt, QSettings, QTimer, QUrl, QObject, pyqtSignal, QSize, QEvent
from PyQt5.QtGui import QIcon, QDesktopServices, QColor, QImage, QPixmap, QPainter, QPainterPath, QImageReader, QKeySequence, QFontDatabase
from PyQt5.QtWidgets import (
    QMainWindow, QWidget, QFrame, QLabel, QPushButton, QToolButton, QVBoxLayout,
    QHBoxLayout, QGridLayout, QStackedWidget, QComboBox, QLineEdit, QSpinBox,
    QCheckBox, QProgressBar, QPlainTextEdit, QFileDialog,
    QSizeGrip, QGraphicsDropShadowEffect, QScrollArea, QTabWidget,
    QColorDialog, QSlider, QListWidget, QListWidgetItem, QInputDialog, QScroller,
    QMenu, QButtonGroup, QSizePolicy, QMessageBox, QApplication, QShortcut, QKeySequenceEdit,
)

from github_service import ReleaseCheckWorker, AssetDownloadWorker, StaticContentWorker, RemoteImageWorker
from logging_setup import configure_logging, log_file, user_data_dir
from minecraft_service import (VersionListWorker, LoaderVersionListWorker, InstallMinecraftWorker, LaunchWorker,
                               DownloadCancelled)
from profile_manager import ProfileManager, ProfileError
from appearance_manager import AppearanceManager, PRESETS, COLOR_LABELS
from toast_notifications import ToastNotification
from path_utils import migrate_game_data, resolve_launcher_root, selected_base_from_root
from version import LAUNCHER_NAME, LAUNCHER_VERSION, GITHUB_API_LATEST
from ui_controls import (WheelSafeComboBox, WheelSafeSpinBox, WheelSafeSlider, WheelSafeTabBar, SmoothScrollArea, SmoothListWidget)
from mod_service import (list_mod_files, set_mod_enabled, add_local_mods,
                         ModrinthSearchWorker, ModrinthProjectDetailsWorker,
                         ModrinthImageWorker, ModrinthInstallWorker)
from modpack_service import ModpackImportWorker, inspect_modpack
from secure_archive import validate_zip, safe_extract_zip
from instance_import import LocalVersionImportWorker
from storage_worker import StorageMigrationWorker
from version_metadata import read_version_metadata
from neoforge_support import find_installed_neoforge_version
from modrinth_ui import ModrinthCatalogWidget, ModrinthProjectDetailsDialog
from activity_drawer import ActivityDrawer
from download_control import DownloadRateLimiter, DownloadTaskControl
from fiercy_pack import (FiercyPackSyncWorker, PACK_DEFAULT_MINECRAFT, PACK_DEFAULT_LOADER,
                         PACK_DEFAULT_LOADER_VERSION, PACK_ID, PACK_NAME)

log = logging.getLogger("fiercy.ui")
ROOT = Path(__file__).resolve().parent


class WallpaperLabel(QLabel):
    """Background photo rendered with a cover crop and a readability overlay."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._source = QPixmap()
        self._loaded_path = ""
        self._overlay_alpha = 100
        self._corner_radius = 22
        self.setObjectName("LauncherWallpaper")
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setStyleSheet("background: transparent; border: 0;")

    def set_image(self, path: str) -> bool:
        try:
            image_path = Path(path).expanduser().resolve()
            if not image_path.is_file() or image_path.stat().st_size > 32 * 1024 * 1024:
                return False
            if self._loaded_path == str(image_path) and not self._source.isNull():
                self._render_image()
                self.show()
                return True
            reader = QImageReader(str(image_path))
            reader.setAutoTransform(True)
            dimensions = reader.size()
            if dimensions.isValid():
                width, height = dimensions.width(), dimensions.height()
                if width <= 0 or height <= 0 or width * height > 24_000_000:
                    return False
                scale = min(1.0, 4096 / max(width, height))
                if scale < 1.0:
                    reader.setScaledSize(QSize(max(1, int(width * scale)), max(1, int(height * scale))))
            image = QPixmap.fromImage(reader.read())
        except (OSError, RuntimeError):
            return False
        if image.isNull():
            return False
        self._source = image
        self._loaded_path = str(image_path)
        self._render_image()
        self.show()
        self.lower()
        return True

    def clear_image(self) -> None:
        self._source = QPixmap()
        self._loaded_path = ""
        self.clear()
        self.hide()

    def set_overlay_alpha(self, alpha: int) -> None:
        self._overlay_alpha = max(0, min(210, int(alpha)))
        self.update()

    def set_corner_radius(self, radius: int) -> None:
        self._corner_radius = max(0, min(48, int(radius)))
        self.update()

    def update_parent_geometry(self) -> None:
        if self.parentWidget() is not None:
            self.setGeometry(self.parentWidget().rect())
        self._render_image()

    def _render_image(self) -> None:
        # Рендер выполняется в paintEvent, чтобы изображение не выходило
        # за скруглённые углы окна на Windows.
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._render_image()

    def paintEvent(self, event):
        if self._source.isNull():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        clip = QPainterPath()
        clip.addRoundedRect(0.0, 0.0, float(self.width()), float(self.height()),
                            float(self._corner_radius), float(self._corner_radius))
        painter.setClipPath(clip)
        scaled = self._source.scaled(self.size(), Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        x = max(0, (scaled.width() - self.width()) // 2)
        y = max(0, (scaled.height() - self.height()) // 2)
        painter.drawPixmap(0, 0, scaled.copy(x, y, self.width(), self.height()))
        if self._overlay_alpha:
            painter.fillRect(self.rect(), QColor(4, 8, 16, self._overlay_alpha))
        painter.end()


class ModInstallTaskRelay(QObject):
    """Переносит события QThread в GUI-поток вместе с ID задачи."""
    result = pyqtSignal(str, object, str)
    progress = pyqtSignal(str, str)
    warnings = pyqtSignal(str, object)
    finished = pyqtSignal(str)


class TitleBar(QFrame):
    """Собственная верхняя панель окна без системной рамки."""

    def __init__(self, window: "LauncherWindow"):
        super().__init__(window)
        self.window = window
        self.setObjectName("TitleBar")
        self.setFixedHeight(66)
        self._drag_offset = None
        row = QHBoxLayout(self)
        row.setContentsMargins(20, 0, 14, 0)
        row.setSpacing(12)
        mark = QLabel("F")
        mark.setObjectName("BrandMark")
        mark.setAlignment(Qt.AlignCenter)
        mark.setFixedSize(38, 38)
        row.addWidget(mark)
        name_col = QVBoxLayout()
        name_col.setSpacing(0)
        title = QLabel("FIERCY LAUNCHER")
        title.setObjectName("WindowTitle")
        subtitle = QLabel(f"MINECRAFT JAVA EDITION  ·  {LAUNCHER_VERSION}")
        subtitle.setObjectName("WindowSubtitle")
        name_col.addWidget(title)
        name_col.addWidget(subtitle)
        row.addLayout(name_col)
        row.addStretch(1)
        self.notifications_button = QToolButton()
        self.notifications_button.setObjectName("NotificationBell")
        self.notifications_button.setText("♧  0")
        self.notifications_button.setToolTip("История уведомлений")
        self.notifications_button.clicked.connect(window.toggle_notifications)
        row.addWidget(self.notifications_button)
        self.status = QLabel("●  ГОТОВ")
        self.status.setObjectName("StatusText")
        row.addWidget(self.status)
        for symbol, tooltip, callback, object_name in (
                ("−", "Свернуть", window.showMinimized, "WindowControl"),
                ("▢", "Развернуть", window.toggle_maximized, "WindowControl"),
                ("×", "Закрыть", window.close, "CloseControl"),
        ):
            button = QToolButton()
            button.setObjectName(object_name)
            button.setText(symbol)
            button.setToolTip(tooltip)
            button.clicked.connect(callback)
            row.addWidget(button)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and not self.window.isMaximized():
            self._drag_offset = event.globalPos() - self.window.frameGeometry().topLeft()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None and event.buttons() & Qt.LeftButton:
            self.window.move(event.globalPos() - self._drag_offset)
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_offset = None
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        self.window.toggle_maximized()
        super().mouseDoubleClickEvent(event)


class LauncherWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.settings = QSettings("Fiercy", "FiercyLauncher")
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Window)
        # The launcher must remain an opaque native window. Only child cards may
        # be translucent over the selected wallpaper; the desktop/chat behind
        # the application must never bleed through the entire launcher surface.
        self.setAttribute(Qt.WA_TranslucentBackground, False)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setAutoFillBackground(True)
        screen = QApplication.primaryScreen()
        available = screen.availableGeometry() if screen is not None else None
        screen_width = available.width() if available is not None else 1366
        screen_height = available.height() if available is not None else 768
        # Удобный стартовый размер в оконном режиме; не заставляет пользователя
        # разворачивать окно, но оставляет нормальную ширину каталогу и карточкам.
        min_width = min(820, max(680, screen_width - 48))
        min_height = min(540, max(460, screen_height - 48))
        self.setMinimumSize(min_width, min_height)
        default_width = min(max(960, int(screen_width * 0.80)), min(1360, screen_width - 48))
        default_height = min(max(620, int(screen_height * 0.82)), min(880, screen_height - 48))
        self.resize(default_width, default_height)
        icon_path = ROOT / "assets" / "icon.ico"
        if icon_path.is_file():
            self.setWindowIcon(QIcon(str(icon_path)))

        default_root = Path.home() / "FiercyLauncher"
        stored_root = self.settings.value("game/directory", str(default_root))
        self.game_root = Path(str(stored_root)).expanduser().resolve()
        self.game_root.mkdir(parents=True, exist_ok=True)
        self.profile_manager = ProfileManager(self.game_root)
        profiles = self.profile_manager.all()
        saved_profile_id = str(self.settings.value("profiles/active", ""))
        self.active_profile_id = saved_profile_id if self.profile_manager.get(saved_profile_id) else (
            profiles[0]["id"] if profiles else "")
        self.catalog_profile_id = self.active_profile_id

        self.versions: list[dict] = []
        self.remote_launcher_config: dict = {}
        self.remote_versions_config: dict = {}
        self.maintenance_mode = False
        self.minimum_version_block = False
        self.workers: list = []
        self.version_worker = None
        self.install_worker = None
        self.launch_worker = None
        self.release_worker = None
        self.download_worker = None
        self.content_worker = None
        self.banner_worker = None
        self.mod_search_worker = None
        self.mod_details_worker = None
        self.mod_install_worker = None  # Совместимость с прежним интерфейсом закрытия окна.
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
        self.profile_loader_worker = None
        self._mod_install_project_type = "mod"
        self._pending_modpack_download = ""
        self._launch_button_in_use = None
        self._game_process_pid = 0
        self.modpack_worker = None
        self._modpack_task_id = ""
        self.local_import_worker = None
        self.storage_worker = None
        self._install_profile_id = None
        self._install_task_id = ""
        self._local_import_profile_id = None
        self._modpack_profile_id = None
        self._mod_install_profile_id = None
        self.fiercyzombi_worker = None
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
        self._download_tasks: dict[str, dict] = {}
        self._download_task_workers: dict[str, object] = {}
        saved_limit = self.settings.value("downloads/max_speed_mbps", 0, type=int)
        self.download_rate_limiter = DownloadRateLimiter(saved_limit)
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
        self.modrinth_details_page = None
        self.appearance_manager = AppearanceManager(self.settings)
        self.appearance_data = self.appearance_manager.load()
        self.appearance_palette = dict(self.appearance_data["palette"])
        self.appearance_geometry = dict(self.appearance_data["geometry"])
        self._build_ui()
        self.toast = ToastNotification(self)
        self.activity_drawer = ActivityDrawer(
            self.window_root, speed_limit_mbps=self.download_rate_limiter.limit_mbps,
            filters=self._notification_filters,
        )
        self.activity_drawer.pauseRequested.connect(self.pause_download_task)
        self.activity_drawer.resumeRequested.connect(self.resume_download_task)
        self.activity_drawer.cancelRequested.connect(self.cancel_download_task)
        self.activity_drawer.removeRequested.connect(self.remove_download_task)
        self.activity_drawer.speedLimitChanged.connect(self._set_download_speed_limit)
        self.activity_drawer.notificationRead.connect(self._mark_notification_read)
        self.activity_drawer.filtersChanged.connect(self._set_notification_filters)
        self.activity_drawer.clearReadRequested.connect(self._clear_read_notifications)
        self.activity_drawer.closeRequested.connect(self.activity_drawer.hide)
        self._refresh_notifications()
        self._refresh_activity_drawer()
        self._connect_settings_tracking()
        self._configure_hotkeys()
        self._settings_committed = self._settings_snapshot()
        self.apply_theme()
        self._refresh_profiles()
        self._refresh_installed_versions()
        self.log_timer = QTimer(self)
        self.log_timer.timeout.connect(self._refresh_logs)
        self.log_timer.start(7000)
        QTimer.singleShot(250, self._startup)

    # -------------------------- Basic layout --------------------------
    def _build_ui(self):
        root = QWidget()
        root.setObjectName("WindowRoot")
        root.setAttribute(Qt.WA_StyledBackground, True)
        root.setAttribute(Qt.WA_OpaquePaintEvent, True)
        root.setAutoFillBackground(True)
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

        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        self.sidebar = sidebar
        sidebar.setFixedWidth(min(216, max(170, int(self.appearance_geometry.get("sidebar_width", 216)))))
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(15, 20, 15, 16)
        side.setSpacing(9)
        kicker = QLabel("РАЗДЕЛЫ")
        kicker.setObjectName("Eyebrow")
        side.addWidget(kicker)
        self.nav_buttons = []
        for title, icon in (("Игра", "▣"), ("Моды и сборки", "◉"), ("FiercyCity", "✦"),
                            ("Настройки", "⚙"), ("Обновления и логи", "⌁")):
            button = QPushButton(f"{icon}    {title}")
            button.setObjectName("NavButton")
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(lambda checked=False, idx=len(self.nav_buttons): self.navigate(idx))
            self.nav_buttons.append(button)
            side.addWidget(button)
        side.addStretch(1)
        self.downloads_button = QPushButton("↓    Загрузки")
        self.downloads_button.setObjectName("NavButton")
        self.downloads_button.setCursor(Qt.PointingHandCursor)
        self.downloads_button.setToolTip("Открыть общий центр загрузок")
        self.downloads_button.clicked.connect(self.toggle_downloads)
        side.addWidget(self.downloads_button)

        body.addWidget(sidebar)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        self.content_layout = content_layout
        content_layout.setContentsMargins(16, 14, 16, 10)
        content_layout.setSpacing(12)
        body.addWidget(content, 1)
        self.stack = QStackedWidget()
        content_layout.addWidget(self.stack, 1)
        self.stack.addWidget(self._build_game_page())  # 0 — игра
        self.stack.addWidget(self._build_profile_page())  # 1 — профили и моды
        self.stack.addWidget(self._build_fiercycity_page())  # 2 — FiercyCity
        self.stack.addWidget(self._build_settings_page())  # 3 — настройки
        self.stack.addWidget(self._build_updates_page())  # 4 — обновления и логи
        self.settings_page_index = 3
        self.settings_page_widget = self.stack.widget(self.settings_page_index)
        grip_row = QHBoxLayout()
        grip_row.addStretch(1)
        grip_row.addWidget(QSizeGrip(root))
        content_layout.addLayout(grip_row)
        self.setCentralWidget(root)
        self.navigate(0)

    def _card_widget(self, hero: bool = False) -> QFrame:
        frame = QFrame()
        frame.setObjectName("HeroCard" if hero else "Card")
        if self.appearance_geometry.get("shadows", True):
            shadow = QGraphicsDropShadowEffect(frame)
            shadow.setBlurRadius(25 if hero else 19)
            shadow.setOffset(0, 7 if hero else 4)
            shadow.setColor(QColor(0, 0, 0, 85 if hero else 58))
            frame.setGraphicsEffect(shadow)
        return frame

    def _scroll_page(self):
        scroll = SmoothScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroll.verticalScrollBar().setSingleStep(22)
        QScroller.grabGesture(scroll.viewport(), QScroller.TouchGesture)
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(2, 4, 5, 10)
        layout.setSpacing(15)
        scroll.setWidget(page)
        return scroll, layout

    def _heading(self, eyebrow: str, title: str, description: str = "") -> QWidget:
        holder = QWidget()
        box = QVBoxLayout(holder)
        box.setContentsMargins(0, 0, 0, 4)
        box.setSpacing(5)
        a = QLabel(eyebrow.upper())
        a.setObjectName("Eyebrow")
        b = QLabel(title)
        b.setObjectName("PageHeading")
        box.addWidget(a)
        box.addWidget(b)
        if description:
            c = QLabel(description)
            c.setObjectName("Muted")
            c.setWordWrap(True)
            box.addWidget(c)
        return holder

    def _section_card(self, title: str, description: str = ""):
        card = self._card_widget()
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)
        label = QLabel(title)
        label.setStyleSheet("font-size: 12pt; font-weight: 800;")
        layout.addWidget(label)
        if description:
            copy = QLabel(description)
            copy.setObjectName("Muted")
            copy.setWordWrap(True)
            layout.addWidget(copy)
        return card, layout

    def _button(self, text: str, primary: bool = False, danger: bool = False) -> QPushButton:
        button = QPushButton(text)
        button.setObjectName("PrimaryButton" if primary else ("DangerButton" if danger else "SecondaryButton"))
        button.setCursor(Qt.PointingHandCursor)
        return button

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
        for widget in page.findChildren(QWidget):
            if widget.property("settingsTransient"):
                continue
            if isinstance(widget, QLineEdit):
                widget.textChanged.connect(self._settings_changed)
            elif isinstance(widget, QSpinBox):
                widget.valueChanged.connect(self._settings_changed)
            elif isinstance(widget, QSlider):
                widget.valueChanged.connect(self._settings_changed)
            elif isinstance(widget, QCheckBox):
                widget.toggled.connect(self._settings_changed)
            elif isinstance(widget, QComboBox):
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

    def _build_game_page(self):
        scroll, layout = self._scroll_page()
        hero = self._card_widget(hero=True)
        hero.setMinimumHeight(190)
        row = QHBoxLayout(hero)
        row.setContentsMargins(30, 22, 28, 22)
        row.setSpacing(22)
        left = QVBoxLayout()
        left.setSpacing(9)
        eyebrow = QLabel("FIERCY LAUNCHER  ·  JAVA EDITION")
        eyebrow.setObjectName("Eyebrow")
        title = QLabel("Твой Minecraft начинается здесь.")
        title.setObjectName("HeroTitle")
        copy = QLabel("Выбери обычную версию или свою сборку — и возвращайся в игру. Всё нужное для модов и настроек собрано в одном месте.")
        copy.setObjectName("HeroCopy")
        copy.setWordWrap(True)
        left.addWidget(eyebrow)
        left.addWidget(title)
        left.addWidget(copy)
        left.addStretch(1)
        chip = QLabel("●  ВЫБЕРИ, ВО ЧТО ИГРАТЬ")
        chip.setObjectName("Pill")
        left.addWidget(chip, 0, Qt.AlignLeft)
        row.addLayout(left, 1)
        emblem = QLabel("F")
        emblem.setObjectName("HeroEmblem")
        emblem.setAlignment(Qt.AlignCenter)
        emblem.setFixedSize(120, 120)
        row.addWidget(emblem)
        layout.addWidget(hero)

        install_card, install_box = self._section_card(
            "Выбери игру",
            "Здесь собраны установленные версии Minecraft и твои сборки. Новую сборку можно создать в разделе «Моды и сборки»."
        )
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(12)
        grid.addWidget(QLabel("Версия Minecraft"), 0, 0)
        version_row = QHBoxLayout()
        self.version_combo = WheelSafeComboBox()
        self.version_combo.setMinimumHeight(46)
        version_row.addWidget(self.version_combo, 1)
        self.refresh_versions_button = self._button("↻")
        self.refresh_versions_button.setFixedWidth(50)
        self.refresh_versions_button.setToolTip("Обновить официальный список релизов Minecraft")
        self.refresh_versions_button.clicked.connect(self.load_versions)
        version_row.addWidget(self.refresh_versions_button)
        grid.addLayout(version_row, 0, 1)
        grid.addWidget(QLabel("Тип установки"), 1, 0)
        vanilla_label = QLabel("Vanilla · без загрузчика модов")
        vanilla_label.setObjectName("StatusText")
        grid.addWidget(vanilla_label, 1, 1)
        install_box.addLayout(grid)
        self.install_progress = QProgressBar()
        self.install_progress.setRange(0, 100)
        self.install_progress.hide()
        install_box.addWidget(self.install_progress)
        self.install_status = QLabel("Готов к установке. Java будет подготовлена автоматически.")
        self.install_status.setObjectName("StatusText")
        install_box.addWidget(self.install_status)
        install_row = QHBoxLayout()
        self.install_button = self._button("↓  УСТАНОВИТЬ / ПРОВЕРИТЬ", primary=True)
        self.install_button.setMinimumHeight(48)
        self.install_button.clicked.connect(self.install_selected)
        install_row.addWidget(self.install_button)
        self.cancel_install_button = self._button("Отменить загрузку", danger=True)
        self.cancel_install_button.clicked.connect(self.cancel_install)
        self.cancel_install_button.hide()
        install_row.addWidget(self.cancel_install_button)
        install_row.addStretch(1)
        install_box.addLayout(install_row)
        layout.addWidget(install_card)

        play_card, play_box = self._section_card(
            "Запуск",
            "Выбери версию или сборку, укажи игровой ник и нажми «Играть»."
        )
        nick_row = QHBoxLayout()
        nick_row.addWidget(QLabel("Ник для игры"))
        self.nickname_edit = QLineEdit(str(self.settings.value("profile/nickname", "")))
        self.nickname_edit.setPlaceholderText("Ник Minecraft")
        self.nickname_edit.setMinimumHeight(40)
        nick_row.addWidget(self.nickname_edit, 1)
        play_box.addLayout(nick_row)
        play_row = QHBoxLayout()
        self.installed_combo = WheelSafeComboBox()
        self.installed_combo.setMinimumHeight(52)
        play_row.addWidget(self.installed_combo, 1)
        self.refresh_installed_button = self._button("↻")
        self.refresh_installed_button.setFixedWidth(50)
        self.refresh_installed_button.setToolTip("Обновить список установленных версий")
        self.refresh_installed_button.clicked.connect(self._refresh_installed_versions)
        play_row.addWidget(self.refresh_installed_button)
        self.play_button = self._button("▶    ИГРАТЬ", primary=True)
        self.play_button.setMinimumHeight(54)
        self.play_button.setMinimumWidth(205)
        self.play_button.clicked.connect(self.launch_selected)
        play_row.addWidget(self.play_button)
        play_box.addLayout(play_row)
        layout.addWidget(play_card)
        news_card, news_box = self._section_card("Новости и объявления")
        self.news_label = QLabel("Новости загружаются из content/news.json репозитория GitHub.")
        self.news_label.setObjectName("Muted")
        self.news_label.setWordWrap(True)
        news_box.addWidget(self.news_label)
        self.promo_banner = QLabel()
        self.promo_banner.setObjectName("PromoBanner")
        self.promo_banner.setAlignment(Qt.AlignCenter)
        self.promo_banner.setMinimumHeight(110)
        self.promo_banner.setMaximumHeight(170)
        self.promo_banner.hide()
        news_box.addWidget(self.promo_banner)
        self.refresh_content_button = self._button("Обновить новости")
        self.refresh_content_button.clicked.connect(self.load_static_content)
        news_box.addWidget(self.refresh_content_button, 0, Qt.AlignLeft)
        layout.addWidget(news_card)

        layout.addStretch(1)
        return scroll

    def _build_profile_page(self):
        scroll = SmoothScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.verticalScrollBar().setSingleStep(22)
        QScroller.grabGesture(scroll.viewport(), QScroller.TouchGesture)
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        layout.addWidget(self._heading(
            "ТВОЯ ИГРА — ТВОИ ПРАВИЛА", "Моды и сборки",
            "Найди сборку по душе или собери свою. А когда захочется перемен — добавляй моды, ресурспаки и шейдеры."
        ))

        profiles_card, profiles_box = self._section_card(
            "Мои сборки",
            "Здесь живут твои сборки. Выбери одну, чтобы управлять её содержимым и запускать игру."
        )
        # Hidden compatibility selector is kept for existing internal workflows;
        # the visible selector is a proper list of build cards instead of a tiny
        # drop-down that makes several profiles hard to understand.
        self.profiles_combo = WheelSafeComboBox()
        self.profiles_combo.hide()
        self.profiles_combo.currentIndexChanged.connect(self._profile_page_combo_changed)
        self.profiles_list = SmoothListWidget()
        self.profiles_list.setObjectName("MyProfilesList")
        self.profiles_list.setSelectionMode(QListWidget.SingleSelection)
        self.profiles_search_edit = QLineEdit()
        self.profiles_search_edit.setPlaceholderText("⌕  Найти сборку по названию, Minecraft или загрузчику…")
        self.profiles_search_edit.setClearButtonEnabled(True)
        self.profiles_search_edit.textChanged.connect(self._filter_profile_cards)
        profiles_box.addWidget(self.profiles_search_edit)
        self.profiles_list.setMinimumHeight(112)
        self.profiles_list.setMaximumHeight(254)
        self.profiles_list.setUniformItemSizes(True)
        self.profiles_list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.profiles_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.profiles_list.itemClicked.connect(self._profile_card_clicked)
        profiles_box.addWidget(self.profiles_list)
        row = QHBoxLayout()
        # Creation already has a persistent action in the workspace toolbar.
        # Keep the compatibility attribute for old callbacks, but avoid showing
        # the same action twice inside the selected-profile card.
        self.create_profile_button = self._button("＋ Создать сборку", primary=True)
        self.create_profile_button.clicked.connect(self.create_profile)
        self.create_profile_button.hide()
        self.rename_profile_button = self._button("Переименовать")
        self.rename_profile_button.clicked.connect(self.rename_profile)
        row.addWidget(self.rename_profile_button)
        self.delete_profile_button = self._button("Удалить", danger=True)
        self.delete_profile_button.clicked.connect(self.delete_profile)
        row.addWidget(self.delete_profile_button)
        row.addStretch(1)
        profiles_box.addLayout(row)
        self.profile_summary_label = QLabel("Сборка не выбрана")
        self.profile_summary_label.setObjectName("StatusText")
        profiles_box.addWidget(self.profile_summary_label)
        self.profile_folder_label = QLabel("")
        self.profile_folder_label.setObjectName("Muted")
        self.profile_folder_label.setWordWrap(True)
        profiles_box.addWidget(self.profile_folder_label)
        self.profile_header_card = profiles_card
        layout.addWidget(profiles_card)

        setup_card, setup_box = self._section_card(
            "Версия загрузчика",
            "Версию Minecraft и тип загрузчика выбирают при создании сборки. Здесь можно обновить только сам загрузчик."
        )
        setup_grid = QGridLayout()
        setup_grid.setHorizontalSpacing(12)
        setup_grid.setVerticalSpacing(10)
        setup_grid.addWidget(QLabel("Minecraft"), 0, 0)
        self.profile_setup_version_combo = WheelSafeComboBox()
        self.profile_setup_version_combo.setMinimumHeight(42)
        self.profile_setup_version_combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        setup_grid.addWidget(self.profile_setup_version_combo, 0, 1)
        setup_grid.addWidget(QLabel("Загрузчик"), 1, 0)
        self.profile_setup_loader_combo = WheelSafeComboBox()
        for label, value in (("Vanilla", "vanilla"), ("Fabric", "fabric"), ("Forge", "forge"),
                             ("NeoForge", "neoforge"), ("Quilt", "quilt")):
            self.profile_setup_loader_combo.addItem(label, value)
        self.profile_setup_loader_combo.setMinimumHeight(42)
        self.profile_setup_loader_combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        setup_grid.addWidget(self.profile_setup_loader_combo, 1, 1)
        setup_grid.addWidget(QLabel("Версия загрузчика"), 2, 0)
        self.profile_setup_loader_version_combo = WheelSafeComboBox()
        self.profile_setup_loader_version_combo.addItem("Последняя стабильная", "")
        self.profile_setup_loader_version_combo.setMinimumHeight(42)
        self.profile_setup_loader_version_combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        setup_grid.addWidget(self.profile_setup_loader_version_combo, 2, 1)
        setup_grid.setColumnStretch(1, 1)
        setup_box.addLayout(setup_grid)
        self.profile_setup_status = QLabel("Выбери сборку или создай новую.")
        self.profile_setup_status.setObjectName("Muted")
        self.profile_setup_status.setWordWrap(True)
        setup_box.addWidget(self.profile_setup_status)
        self.neoforge_download_button = self._button("Открыть прямую загрузку NeoForge")
        self.neoforge_download_button.clicked.connect(self.open_neoforge_download)
        self.neoforge_download_button.setVisible(False)
        setup_box.addWidget(self.neoforge_download_button, 0, Qt.AlignLeft)
        self.profile_setup_card = setup_card
        layout.addWidget(setup_card)

        actions_card, actions_box = self._section_card(
            "Настроить и запустить",
            "Открой папку сборки, проверь файлы или установи обновления. Когда всё готово — запускай."
        )
        action_groups = QHBoxLayout()
        action_groups.setSpacing(12)

        files_group = QFrame()
        files_group.setObjectName("ActionGroup")
        files_group_layout = QVBoxLayout(files_group)
        files_group_layout.setContentsMargins(12, 10, 12, 10)
        files_group_layout.setSpacing(8)
        files_title = QLabel("ФАЙЛЫ И ПАРАМЕТРЫ")
        files_title.setObjectName("SectionTitle")
        files_group_layout.addWidget(files_title)
        files_actions = QHBoxLayout()
        open_folder = self._button("📁 Открыть папку сборки")
        open_folder.clicked.connect(self.open_profile_folder)
        files_actions.addWidget(open_folder)
        self.save_profile_button = self._button("Сохранить параметры")
        self.save_profile_button.clicked.connect(self.save_profile_setup)
        files_actions.addWidget(self.save_profile_button)
        files_actions.addStretch(1)
        files_group_layout.addLayout(files_actions)
        action_groups.addWidget(files_group, 1)

        run_group = QFrame()
        run_group.setObjectName("ActionGroup")
        run_group_layout = QVBoxLayout(run_group)
        run_group_layout.setContentsMargins(12, 10, 12, 10)
        run_group_layout.setSpacing(8)
        run_title = QLabel("УСТАНОВКА И ЗАПУСК")
        run_title.setObjectName("SectionTitle")
        run_group_layout.addWidget(run_title)
        run_actions = QHBoxLayout()
        self.install_profile_button = self._button("⬇ Установить / проверить", primary=True)
        self.install_profile_button.clicked.connect(self.install_profile)
        run_actions.addWidget(self.install_profile_button)
        self.cancel_profile_install_button = self._button("Отменить загрузку", danger=True)
        self.cancel_profile_install_button.clicked.connect(self.cancel_install)
        self.cancel_profile_install_button.hide()
        run_actions.addWidget(self.cancel_profile_install_button)
        self.play_profile_button = self._button("▶ Играть в сборку", primary=True)
        self.play_profile_button.clicked.connect(self.launch_active_profile)
        run_actions.addWidget(self.play_profile_button)
        run_actions.addStretch(1)
        run_group_layout.addLayout(run_actions)
        action_groups.addWidget(run_group, 1)
        actions_box.addLayout(action_groups)
        self.profile_actions_card = actions_card
        layout.addWidget(actions_card)

        imports_card, imports_box = self._section_card(
            "Импорт и папки",
            "Перенеси сборку или карту из другого места либо открой нужную игровую папку."
        )
        import_row = QHBoxLayout()
        import_version = self._button("Импортировать локальную версию")
        import_version.clicked.connect(self.import_local_version)
        import_row.addWidget(import_version)
        import_pack = self._button("Импортировать .mrpack")
        import_pack.clicked.connect(self.import_modpack)
        import_row.addWidget(import_pack)
        import_map = self._button("Импортировать карту .zip")
        import_map.clicked.connect(self.import_map_zip)
        import_row.addWidget(import_map)
        self.cancel_modpack_button = self._button("Остановить импорт", danger=True)
        self.cancel_modpack_button.clicked.connect(self.cancel_modpack_import)
        self.cancel_modpack_button.hide()
        import_row.addWidget(self.cancel_modpack_button)
        open_versions = self._button("Общая папка versions")
        open_versions.clicked.connect(lambda: self._open_folder(self.game_root / "versions"))
        import_row.addWidget(open_versions)
        import_row.addStretch(1)
        imports_box.addLayout(import_row)
        self.modpack_progress = QProgressBar()
        self.modpack_progress.setRange(0, 100)
        self.modpack_progress.hide()
        imports_box.addWidget(self.modpack_progress)
        self.profile_imports_card = imports_card
        layout.addWidget(imports_card)

        # Управление установленным содержимым и онлайн-каталог разделены по вкладкам:
        # каталог не прячется внизу длинной страницы вместе со списком файлов.
        self.profile_tabs = QTabWidget()
        self.profile_tabs.setObjectName("ProfileContentTabs")
        self.profile_tabs.setDocumentMode(True)
        self.profile_tabs.setTabBar(WheelSafeTabBar(self.profile_tabs))

        mods_page = QWidget()
        mods_page_layout = QVBoxLayout(mods_page)
        mods_page_layout.setContentsMargins(8, 10, 8, 8)
        mods_page_layout.setSpacing(8)
        mods_card, mods_box = self._section_card(
            "Установлено в сборке",
            "Управляй модами и переходи к ресурспакам и шейдерам. Изменения затронут только выбранную сборку."
        )
        self.profile_mod_search_edit = QLineEdit()
        self.profile_mod_search_edit.setPlaceholderText("⌕  Поиск по названию мода или файла…")
        self.profile_mod_search_edit.setClearButtonEnabled(True)
        self.profile_mod_search_edit.textChanged.connect(self._filter_profile_mod_list)
        self.profile_mod_filter_combo = WheelSafeComboBox()
        self.profile_mod_filter_combo.setEditable(False)
        self.profile_mod_filter_combo.addItem("Все моды", "all")
        self.profile_mod_filter_combo.addItem("Только включённые", "enabled")
        self.profile_mod_filter_combo.addItem("Только отключённые", "disabled")
        self.profile_mod_filter_combo.setMinimumWidth(190)
        filter_row = QHBoxLayout()
        filter_row.addWidget(self.profile_mod_search_edit, 1)
        filter_row.addWidget(self.profile_mod_filter_combo)
        mods_box.addLayout(filter_row)

        self.profile_mod_list = SmoothListWidget()
        self.profile_mod_list.setObjectName("ProfileModsList")
        self.profile_mod_list.setMinimumHeight(300)
        self.profile_mod_list.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.profile_mod_list.setUniformItemSizes(True)
        self.profile_mod_list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        QScroller.grabGesture(self.profile_mod_list.viewport(), QScroller.TouchGesture)
        self.profile_mod_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.profile_mod_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.profile_mod_list.customContextMenuRequested.connect(self._show_mod_context_menu)
        mods_box.addWidget(self.profile_mod_list, 1)

        tools_grid = QGridLayout()
        tools_grid.setHorizontalSpacing(8)
        tools_grid.setVerticalSpacing(8)
        refresh_mods = self._button("↻  Обновить список")
        refresh_mods.clicked.connect(self._refresh_mod_list)
        add_mods = self._button("＋  Добавить .jar", primary=True)
        add_mods.clicked.connect(self.add_local_mod_files)
        toggle_mod = self._button("Включить / отключить")
        toggle_mod.clicked.connect(self.toggle_selected_mod)
        remove_mod = self._button("Удалить мод", danger=True)
        remove_mod.clicked.connect(self.remove_selected_mod)
        open_mods = self._button("📁  Папка mods")
        open_mods.clicked.connect(lambda: self._open_profile_subfolder("mods"))
        open_resources = self._button("Ресурспаки")
        open_resources.clicked.connect(lambda: self._open_profile_subfolder("resourcepacks"))
        open_shaders = self._button("Шейдеры")
        open_shaders.clicked.connect(lambda: self._open_profile_subfolder("shaderpacks"))
        for index, button in enumerate((refresh_mods, add_mods, toggle_mod, remove_mod,
                                        open_mods, open_resources, open_shaders)):
            row, column = divmod(index, 4)
            button.setMinimumHeight(38)
            tools_grid.addWidget(button, row, column)
        mods_box.addLayout(tools_grid)
        self.profile_mod_filter_combo.currentIndexChanged.connect(self._filter_profile_mod_list)
        self.mod_count_label = QLabel("Список модов пуст")
        self.mod_count_label.setObjectName("Muted")
        mods_box.addWidget(self.mod_count_label)
        mods_page_layout.addWidget(mods_card)
        mods_page_layout.addStretch(1)
        self.profile_tabs.addTab(mods_page, "Содержимое сборки")

        catalog_page = QWidget()
        catalog_page_layout = QVBoxLayout(catalog_page)
        catalog_page_layout.setContentsMargins(8, 10, 8, 8)
        catalog_page_layout.setSpacing(8)
        catalog_card, catalog_box = self._section_card(
            "Что поставим в игру?",
            "Выбирай моды, ресурспаки, шейдеры или готовые сборки. Перед установкой укажи, куда сохранить дополнения."
        )
        catalog_controls_widget = QWidget()
        catalog_controls_widget.setObjectName("ModrinthCatalogControls")
        catalog_controls_layout = QVBoxLayout(catalog_controls_widget)
        catalog_controls_layout.setContentsMargins(0, 0, 0, 0)
        catalog_controls_layout.setSpacing(8)
        self.catalog_controls_widget = catalog_controls_widget
        target_row = QHBoxLayout()
        target_row.setSpacing(10)
        target_label = QLabel("КУДА УСТАНАВЛИВАТЬ")
        target_label.setObjectName("SectionTitle")
        target_row.addWidget(target_label)
        self.catalog_profile_combo = WheelSafeComboBox()
        self.catalog_profile_combo.setMinimumHeight(38)
        self.catalog_profile_combo.setMinimumWidth(320)
        self.catalog_profile_combo.setToolTip("Выбери сборку, в папку которой будут установлены моды, ресурспаки и шейдеры.")
        self.catalog_profile_combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.catalog_profile_combo.currentIndexChanged.connect(self._catalog_profile_changed)
        target_row.addWidget(self.catalog_profile_combo, 1)
        self.catalog_target_hint = QLabel("Сначала выбери сборку. Все новые моды и дополнения попадут именно в неё.")
        self.catalog_target_hint.setObjectName("Muted")
        self.catalog_target_hint.setWordWrap(True)
        target_row.addWidget(self.catalog_target_hint, 2)
        catalog_controls_layout.addLayout(target_row)

        filters_row = QHBoxLayout()
        filters_row.setSpacing(8)
        self.mod_content_type_combo = WheelSafeComboBox()
        self.mod_content_type_combo.addItem("Готовые сборки", "modpack")
        self.mod_content_type_combo.addItem("Моды", "mod")
        self.mod_content_type_combo.addItem("Ресурспаки", "resourcepack")
        self.mod_content_type_combo.addItem("Шейдеры", "shader")
        
        self.mod_content_type_combo.hide()
        self.mod_type_button_group = QButtonGroup(self)
        self.mod_type_button_group.setExclusive(True)
        self.mod_type_buttons = {}
        for index, (label, value) in enumerate((("МОДЫ", "mod"), ("РЕСУРСПАКИ", "resourcepack"),
                                                ("ШЕЙДЕРЫ", "shader"), ("ГОТОВЫЕ СБОРКИ", "modpack"))):
            button = QPushButton(label)
            button.setObjectName("ModTypeFilter")
            button.setCheckable(True)
            button.setMinimumHeight(38)
            button.setCursor(Qt.PointingHandCursor)
            button.setFocusPolicy(Qt.NoFocus)
            self.mod_type_button_group.addButton(button, index)
            self.mod_type_buttons[value] = button
            filters_row.addWidget(button, 1)
            button.clicked.connect(lambda checked=False, target=value: self._select_mod_content_type(target))
        self.mod_type_buttons["modpack"].setChecked(True)
        self._set_combo_value(self.mod_content_type_combo, "modpack")
        self.mod_sort_combo = WheelSafeComboBox()
        self.mod_sort_combo.addItem("По загрузкам", "downloads")
        self.mod_sort_combo.addItem("Популярные", "follows")
        self.mod_sort_combo.addItem("Новинки", "newest")
        self.mod_sort_combo.addItem("Недавно обновлялись", "updated")
        self.mod_sort_combo.setMinimumHeight(38)
        filters_row.addWidget(self.mod_sort_combo)
        catalog_controls_layout.addLayout(filters_row)

        search_row = QHBoxLayout()
        self.mod_search_edit = QLineEdit()
        self.mod_search_edit.setPlaceholderText("Найти мод, ресурспак, шейдер или сборку…")
        self.mod_search_edit.setMinimumHeight(40)
        search_row.addWidget(self.mod_search_edit, 1)
        search_button = self._button("Найти", primary=True)
        search_button.clicked.connect(self.search_mods)
        search_row.addWidget(search_button)
        catalog_controls_layout.addLayout(search_row)

        catalog_box.addWidget(self.catalog_controls_widget)
        self.mod_catalog_widget = ModrinthCatalogWidget()
        self.mod_catalog_widget.setMinimumHeight(360)
        self.mod_catalog_widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.mod_catalog_widget.projectDetailsRequested.connect(self.open_modrinth_project_details)
        self.mod_catalog_widget.installRequested.connect(self.install_modrinth_project)
        self.mod_catalog_widget.removeRequested.connect(self.remove_modrinth_project)
        self.mod_catalog_widget.cancelRequested.connect(self.cancel_modrinth_install)
        self.mod_catalog_widget.loadMoreRequested.connect(lambda: self.search_mods(load_more=True))
        self.mod_catalog_stack = QStackedWidget()
        self.mod_catalog_stack.setObjectName("ModrinthContentStack")
        self.mod_catalog_page = QWidget()
        catalog_page_layout_inner = QVBoxLayout(self.mod_catalog_page)
        catalog_page_layout_inner.setContentsMargins(0, 0, 0, 0)
        catalog_page_layout_inner.setSpacing(6)
        catalog_page_layout_inner.addWidget(self.mod_catalog_widget, 1)
        self.mod_status_label = QLabel("Здесь можно найти моды, ресурспаки, шейдеры и готовые сборки.")
        self.mod_status_label.setObjectName("Muted")
        self.mod_status_label.setWordWrap(True)
        catalog_page_layout_inner.addWidget(self.mod_status_label)
        self.mod_catalog_stack.addWidget(self.mod_catalog_page)
        catalog_box.addWidget(self.mod_catalog_stack, 1)
        catalog_page_layout.addWidget(catalog_card, 1)
        self.profile_tabs.addTab(catalog_page, "Каталог")
        layout.addWidget(self.profile_tabs, 1)

        self.mod_search_timer = QTimer(self)
        self.mod_search_timer.setSingleShot(True)
        self.mod_search_timer.setInterval(450)
        self.mod_search_timer.timeout.connect(self.search_mods)
        self.mod_search_edit.textChanged.connect(lambda _text: self.mod_search_timer.start())
        self.mod_search_edit.returnPressed.connect(self.search_mods)
        self.mod_content_type_combo.currentIndexChanged.connect(self._catalog_filters_changed)
        self.mod_sort_combo.currentIndexChanged.connect(self._catalog_filters_changed)
        self.profile_tabs.currentChanged.connect(self._profile_content_tab_changed)
        self.profile_setup_version_combo.currentIndexChanged.connect(self._profile_setup_version_changed)
        self.profile_setup_loader_combo.currentIndexChanged.connect(self._profile_setup_loader_changed)
        self.profile_setup_loader_version_combo.currentIndexChanged.connect(self._profile_setup_changed)
        scroll.setWidget(page)

        # Главная страница раздела — полноценный каталог сборок. Рабочее место
        # с параметрами и файлами показывается отдельно, после выбора сборки.
        self.profile_tabs.removeTab(1)
        self.profile_workspace = QTabWidget()
        self.profile_workspace.setObjectName("ProfileWorkspace")
        self.profile_workspace.setDocumentMode(True)
        self.profile_workspace.tabBar().hide()
        self.profile_workspace.addTab(catalog_page, "Каталог")
        self.profile_workspace.addTab(scroll, "Мои сборки")

        # Profile creation is an ordinary workspace page, not a native modal dialog.
        create_page = QWidget()
        create_page.setObjectName("CreateProfilePage")
        create_layout = QVBoxLayout(create_page)
        create_layout.setContentsMargins(12, 12, 12, 12)
        create_layout.setSpacing(12)
        create_card, create_box = self._section_card(
            "Создание игровой сборки",
            "Выбери Minecraft и загрузчик. Новая сборка получит отдельную папку с понятным названием внутри instances."
        )
        create_grid = QGridLayout()
        create_grid.setHorizontalSpacing(14)
        create_grid.setVerticalSpacing(12)
        create_grid.addWidget(QLabel("Название сборки"), 0, 0)
        self.create_profile_name_edit = QLineEdit()
        self.create_profile_name_edit.setPlaceholderText("Например: Fiercy Survival")
        self.create_profile_name_edit.setMinimumHeight(42)
        create_grid.addWidget(self.create_profile_name_edit, 0, 1)
        create_grid.addWidget(QLabel("Minecraft"), 1, 0)
        self.create_profile_version_combo = WheelSafeComboBox()
        self.create_profile_version_combo.setMinimumHeight(42)
        create_grid.addWidget(self.create_profile_version_combo, 1, 1)
        create_grid.addWidget(QLabel("Загрузчик"), 2, 0)
        self.create_profile_loader_combo = WheelSafeComboBox()
        self.create_profile_loader_combo.setMinimumHeight(42)
        for label, value in (("Vanilla", "vanilla"), ("Fabric", "fabric"), ("Forge", "forge"),
                             ("NeoForge", "neoforge"), ("Quilt", "quilt")):
            self.create_profile_loader_combo.addItem(label, value)
        create_grid.addWidget(self.create_profile_loader_combo, 2, 1)
        create_grid.addWidget(QLabel("Версия загрузчика"), 3, 0)
        self.create_profile_loader_version_combo = WheelSafeComboBox()
        self.create_profile_loader_version_combo.setMinimumHeight(42)
        self.create_profile_loader_version_combo.addItem("Последняя стабильная", "")
        self.create_profile_loader_version_combo.setEnabled(False)
        create_grid.addWidget(self.create_profile_loader_version_combo, 3, 1)
        create_box.addLayout(create_grid)
        self.create_profile_status = QLabel("Для Vanilla отдельная версия загрузчика не требуется.")
        self.create_profile_status.setObjectName("Muted")
        self.create_profile_status.setWordWrap(True)
        create_box.addWidget(self.create_profile_status)
        create_buttons = QHBoxLayout()
        create_buttons.addStretch(1)
        create_cancel = self._button("Назад")
        create_cancel.clicked.connect(lambda: self._switch_profile_workspace(0))
        create_buttons.addWidget(create_cancel)
        create_submit = self._button("Создать сборку", primary=True)
        create_submit.clicked.connect(self._submit_create_profile)
        create_buttons.addWidget(create_submit)
        create_box.addLayout(create_buttons)
        create_layout.addWidget(create_card)
        create_layout.addStretch(1)
        self.profile_workspace.addTab(create_page, "Создание")
        self.create_profile_version_combo.currentIndexChanged.connect(self._load_create_profile_loader_versions)
        self.create_profile_loader_combo.currentIndexChanged.connect(self._load_create_profile_loader_versions)
        self.create_profile_name_edit.returnPressed.connect(self._submit_create_profile)

        shell = QWidget()
        shell_layout = QVBoxLayout(shell)
        shell_layout.setContentsMargins(0, 0, 0, 0)
        shell_layout.setSpacing(10)
        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)
        self.workspace_catalog_button = self._button("Каталог сборок")
        self.workspace_catalog_button.clicked.connect(lambda: self._switch_profile_workspace(0))
        toolbar.addWidget(self.workspace_catalog_button)
        self.workspace_create_button = self._button("＋ Создать сборку", primary=True)
        self.workspace_create_button.clicked.connect(self.create_profile)
        toolbar.addWidget(self.workspace_create_button)
        self.workspace_mine_button = self._button("Мои сборки")
        self.workspace_mine_button.clicked.connect(lambda: self._switch_profile_workspace(1))
        toolbar.addWidget(self.workspace_mine_button)
        toolbar.addStretch(1)
        shell_layout.addLayout(toolbar)
        shell_layout.addWidget(self.profile_workspace, 1)
        self.profile_workspace.currentChanged.connect(self._profile_workspace_changed)
        self._switch_profile_workspace(0, search=False)
        return shell

    def _switch_profile_workspace(self, index: int, search: bool = True):
        if not hasattr(self, "profile_workspace"):
            return
        self.profile_workspace.setCurrentIndex(index)
        for button, active in ((self.workspace_catalog_button, index == 0),
                               (self.workspace_create_button, index == 2),
                               (self.workspace_mine_button, index == 1)):
            button.setProperty("active", active)
            button.setChecked(active)
            button.setObjectName("PrimaryButton" if active else "SecondaryButton")
            button.style().unpolish(button)
            button.style().polish(button)
        # Загрузку каталога запускает currentChanged; так не создаются два
        # одинаковых запроса при переключении страниц.

    def _profile_workspace_changed(self, index: int):
        if index == 0:
            QTimer.singleShot(0, self.search_mods)
        elif index == 1:
            self._refresh_profiles()
            self._refresh_mod_list()
        elif index == 2:
            self._refresh_create_profile_versions()

    def _update_ram_label(self, gigabytes: int):
        if hasattr(self, "ram_value_label"):
            self.ram_value_label.setText(f"{int(gigabytes)} ГБ  ·  {int(gigabytes) * 1024} МБ")

    def _build_settings_page(self):
        scroll, outer_layout = self._scroll_page()
        outer_layout.addWidget(self._heading(
            "ПАРАМЕТРЫ FIERCY", "Настройки",
            "Настрой лаунчер, Minecraft и внешний вид отдельно. Изменения применяются после сохранения."
        ))

        self.settings_search_edit = QLineEdit()
        self.settings_search_edit.setObjectName("SettingsSearch")
        self.settings_search_edit.setProperty("settingsTransient", True)
        self.settings_search_edit.setPlaceholderText("⌕  Найти настройку: память, Java, графика, шрифт, папка…")
        self.settings_search_edit.setClearButtonEnabled(True)
        self.settings_search_edit.textChanged.connect(self._filter_settings_cards)
        outer_layout.addWidget(self.settings_search_edit)

        self.settings_tabs = QTabWidget()
        self.settings_tabs.setObjectName("SettingsCategoryTabs")
        self.settings_tabs.setDocumentMode(True)
        self.settings_tabs.setTabBar(WheelSafeTabBar(self.settings_tabs))
        outer_layout.addWidget(self.settings_tabs, 1)

        def make_category(title: str):
            page = QWidget()
            page_layout = QVBoxLayout(page)
            page_layout.setContentsMargins(8, 12, 8, 12)
            page_layout.setSpacing(12)
            self.settings_tabs.addTab(page, title)
            return page_layout

        launcher_layout = make_category("Лаунчер")
        minecraft_layout = make_category("Minecraft")
        appearance_layout = make_category("Внешний вид")
        controls_layout = make_category("Управление")
        self._settings_search_targets = []
        self._settings_search_empty = []

        def add_card(target_layout, card, category_index: int, keywords: str):
            target_layout.addWidget(card)
            self._settings_search_targets.append((card, category_index, keywords.casefold()))

        # ── Launcher storage ──────────────────────────────────────────────
        storage_card, storage_box = self._section_card(
            "Папка данных и расположение лаунчера",
            "Выбери родительскую папку. Внутри будет создан каталог FiercyLauncher. Перенос существующих профилей и миров выполняется безопасно, без удаления старых данных."
        )
        storage_grid = QGridLayout()
        storage_grid.setHorizontalSpacing(12)
        storage_grid.setVerticalSpacing(10)
        storage_grid.addWidget(QLabel("Родительская папка"), 0, 0)
        self.game_dir_edit = QLineEdit(str(selected_base_from_root(self.game_root)))
        self.game_dir_edit.setPlaceholderText(r"Например D:\Games")
        storage_grid.addWidget(self.game_dir_edit, 0, 1)
        browse_game = self._button("Выбрать папку")
        browse_game.clicked.connect(self._browse_game_dir)
        storage_grid.addWidget(browse_game, 0, 2)
        self.resolved_root_label = QLabel(f"Используется: {self.game_root}")
        self.resolved_root_label.setObjectName("Muted")
        self.resolved_root_label.setWordWrap(True)
        storage_grid.addWidget(self.resolved_root_label, 1, 1, 1, 2)
        location_hint = QLabel(
            "В portable EXE-версии программа установится в выбранный каталог. Игровые библиотеки, профили и сохранения будут перенесены в новый корень."
        )
        location_hint.setObjectName("Muted")
        location_hint.setWordWrap(True)
        storage_grid.addWidget(location_hint, 2, 1, 1, 2)
        storage_box.addLayout(storage_grid)
        add_card(launcher_layout, storage_card, 0, "папка каталог данные хранилище расположение диск путь перенос лаунчер")

        updates_card, updates_box = self._section_card(
            "Обновления FiercyLauncher",
            "Проверка GitHub Releases происходит до открытия главного окна. Архив сверяется по SHA-256, затем применяется отдельным помощником обновления."
        )
        self.auto_update_check = QCheckBox("Автоматически скачивать и устанавливать новые версии")
        self.auto_update_check.setChecked(self.settings.value("updates/auto_install", True, type=bool))
        updates_box.addWidget(self.auto_update_check)
        add_card(launcher_layout, updates_card, 0, "обновления версия github releases автоматическое обновление лаунчер")

        discord_card, discord_box = self._section_card(
            "Discord — игровая активность",
            "Без Rich Presence, Application ID и дополнительных данных. Discord может показывать «Играет в FiercyLauncher», когда зарегистрированное приложение запущено."
        )
        discord_hint = QLabel(
            "Один раз добавь FiercyLauncher.exe в Discord → Зарегистрированные игры. "
            "После этого Discord сам будет определять запущенный лаунчер и показывать только его название. "
            "В исходном запуске через Python Discord увидит python.exe — для красивого статуса используй EXE-версию."
        )
        discord_hint.setObjectName("Muted")
        discord_hint.setWordWrap(True)
        discord_box.addWidget(discord_hint)
        discord_button = self._button("Открыть настройки игровой активности Discord", primary=True)
        discord_button.clicked.connect(self.open_discord_games_settings)
        discord_box.addWidget(discord_button, 0, Qt.AlignLeft)
        add_card(launcher_layout, discord_card, 0, "discord игра активность зарегистрированные игры статус название")

        # ── Minecraft runtime ─────────────────────────────────────────────
        java_card, java_box = self._section_card(
            "Java и оперативная память",
            "Для Minecraft 1.21.x нужна Java 21. Оставь поле Java пустым, чтобы лаунчер сам выбрал или установил подходящий runtime."
        )
        java_grid = QGridLayout()
        java_grid.setHorizontalSpacing(12)
        java_grid.setVerticalSpacing(10)
        java_grid.addWidget(QLabel("Java (необязательно)"), 0, 0)
        self.java_edit = QLineEdit(str(self.settings.value("game/java_path", "")))
        self.java_edit.setPlaceholderText("Автоматический выбор Java — рекомендуется")
        java_grid.addWidget(self.java_edit, 0, 1)
        browse_java = self._button("Обзор")
        browse_java.clicked.connect(self._browse_java)
        java_grid.addWidget(browse_java, 0, 2)
        java_box.addLayout(java_grid)

        total_gb = max(4, int(psutil.virtual_memory().total // (1024 ** 3)))
        max_ram_gb = max(2, min(64, total_gb - 2))
        ram_holder = QWidget()
        ram_layout = QVBoxLayout(ram_holder)
        ram_layout.setContentsMargins(0, 4, 0, 0)
        ram_layout.setSpacing(8)
        ram_header = QHBoxLayout()
        ram_header.addWidget(QLabel("Выделенная память"), 1)
        self.ram_value_label = QLabel()
        self.ram_value_label.setObjectName("StatusText")
        ram_header.addWidget(self.ram_value_label)
        ram_layout.addLayout(ram_header)
        self.ram_slider = WheelSafeSlider(Qt.Horizontal)
        self.ram_slider.setRange(2, max_ram_gb)
        self.ram_slider.setSingleStep(1)
        self.ram_slider.setPageStep(2)
        self.ram_slider.setTickInterval(2)
        self.ram_slider.setTickPosition(QSlider.TicksBelow)
        saved_ram = int(self.settings.value("game/ram", min(6, max_ram_gb)))
        self.ram_slider.setValue(max(2, min(max_ram_gb, saved_ram)))
        self.ram_slider.valueChanged.connect(self._update_ram_label)
        ram_layout.addWidget(self.ram_slider)
        preset_row = QHBoxLayout()
        preset_row.addWidget(QLabel("Быстрый выбор:"))
        for gigabytes in (2, 4, 6, 8, 12, 16, 24):
            if gigabytes > max_ram_gb:
                continue
            preset = self._button(f"{gigabytes} ГБ")
            preset.setMinimumHeight(30)
            preset.clicked.connect(lambda _checked=False, value=gigabytes: self.ram_slider.setValue(value))
            preset_row.addWidget(preset)
        preset_row.addStretch(1)
        ram_layout.addLayout(preset_row)
        ram_hint = QLabel(f"Доступно физически: {total_gb} ГБ · резерв для Windows: минимум 2 ГБ · максимум лаунчера: {max_ram_gb} ГБ")
        ram_hint.setObjectName("Muted")
        ram_hint.setWordWrap(True)
        ram_layout.addWidget(ram_hint)
        self._update_ram_label(self.ram_slider.value())
        java_box.addWidget(ram_holder)
        self.auto_java_check = QCheckBox("Автоматически устанавливать Java нужной версии для каждой сборки")
        self.auto_java_check.setChecked(self.settings.value("game/auto_java", True, type=bool))
        java_box.addWidget(self.auto_java_check)
        add_card(minecraft_layout, java_card, 1, "java память ram гигабайты оперативная память runtime выделение")

        jvm_card, jvm_box = self._section_card(
            "Дополнительные JVM-аргументы",
            "Не указывай здесь -Xmx — память регулируется ползунком выше. Добавляй только параметры, назначение которых понимаешь."
        )
        self.jvm_edit = QLineEdit(str(self.settings.value("game/jvm_arguments", "")))
        self.jvm_edit.setPlaceholderText("Например: -XX:+UseG1GC -XX:+UnlockExperimentalVMOptions")
        jvm_box.addWidget(self.jvm_edit)
        add_card(minecraft_layout, jvm_card, 1, "jvm аргументы java параметры производительность сборщик мусора")

        graphics_card, graphics_box = self._section_card(
            "Графика и производительность Minecraft",
            "Настройки сохраняются в options.txt выбранной сборки. Другие параметры и пользовательские строки файла сохраняются без изменений."
        )
        preset_row = QHBoxLayout()
        preset_row.addWidget(QLabel("Готовый профиль"))
        self.graphics_preset_combo = WheelSafeComboBox()
        self.graphics_preset_combo.addItem("Сбалансированный", "balanced")
        self.graphics_preset_combo.addItem("Производительность", "performance")
        self.graphics_preset_combo.addItem("Качество", "quality")
        preset_row.addWidget(self.graphics_preset_combo)
        preset_row.addStretch(1)
        graphics_box.addLayout(preset_row)
        graphics_grid = QGridLayout()
        graphics_grid.setHorizontalSpacing(14)
        graphics_grid.setVerticalSpacing(10)
        self.render_distance_spin = WheelSafeSpinBox()
        self.render_distance_spin.setRange(2, 32)
        self.simulation_distance_spin = WheelSafeSpinBox()
        self.simulation_distance_spin.setRange(2, 32)
        self.max_fps_spin = WheelSafeSpinBox()
        self.max_fps_spin.setRange(30, 260)
        self.max_fps_spin.setSpecialValueText("30")
        self.graphics_mode_combo = WheelSafeComboBox()
        for label, value in (("Быстро", "0"), ("Красиво", "1"), ("Великолепно", "2")):
            self.graphics_mode_combo.addItem(label, value)
        self.particles_combo = WheelSafeComboBox()
        for label, value in (("Все", "0"), ("Уменьшено", "1"), ("Минимум", "2")):
            self.particles_combo.addItem(label, value)
        self.clouds_combo = WheelSafeComboBox()
        for label, value in (("Выкл.", "0"), ("Быстро", "1"), ("Красиво", "2")):
            self.clouds_combo.addItem(label, value)
        self.vsync_check = QCheckBox("Вертикальная синхронизация (VSync)")
        self.vsync_check.setChecked(True)
        graphics_grid.addWidget(QLabel("Дальность прорисовки"), 0, 0)
        graphics_grid.addWidget(self.render_distance_spin, 0, 1)
        graphics_grid.addWidget(QLabel("Дальность симуляции"), 0, 2)
        graphics_grid.addWidget(self.simulation_distance_spin, 0, 3)
        graphics_grid.addWidget(QLabel("Ограничение FPS"), 1, 0)
        graphics_grid.addWidget(self.max_fps_spin, 1, 1)
        graphics_grid.addWidget(QLabel("Графика"), 1, 2)
        graphics_grid.addWidget(self.graphics_mode_combo, 1, 3)
        graphics_grid.addWidget(QLabel("Частицы"), 2, 0)
        graphics_grid.addWidget(self.particles_combo, 2, 1)
        graphics_grid.addWidget(QLabel("Облака"), 2, 2)
        graphics_grid.addWidget(self.clouds_combo, 2, 3)
        graphics_grid.addWidget(self.vsync_check, 3, 0, 1, 2)
        graphics_box.addLayout(graphics_grid)
        graphics_hint = QLabel(
            "Производительность: 8 чанков, короткая симуляция, быстрые облака/частицы. "
            "Качество: больше чанков и полный визуальный эффект. Это стандартные параметры Minecraft; сторонние моды оптимизации не устанавливаются автоматически."
        )
        graphics_hint.setObjectName("Muted")
        graphics_hint.setWordWrap(True)
        graphics_box.addWidget(graphics_hint)
        self.graphics_preset_combo.currentIndexChanged.connect(self._apply_graphics_preset)
        self._load_minecraft_options()
        add_card(minecraft_layout, graphics_card, 1, "minecraft графика fps чанки прорисовка симуляция частицы облака vsync производительность оптимизация")

        versions_card, versions_box = self._section_card(
            "Список версий Minecraft",
            "Снапшоты, тестовые сборки и предварительные версии скрыты по умолчанию."
        )
        self.show_snapshots_check = QCheckBox("Показывать снапшоты и предварительные версии Minecraft")
        self.show_snapshots_check.setChecked(self.settings.value("versions/show_snapshots", False, type=bool))
        self.show_snapshots_check.toggled.connect(self._version_snapshot_setting_changed)
        versions_box.addWidget(self.show_snapshots_check)
        add_card(minecraft_layout, versions_card, 1, "версия minecraft snapshot снапшоты предварительные версии")

        # ── Appearance ────────────────────────────────────────────────────
        appearance_card, appearance_box = self._section_card(
            "Тема и персонализация",
            "Цвета и размеры применяются как предварительный просмотр. Постоянно изменения сохраняются кнопкой внизу страницы."
        )
        preset_row = QHBoxLayout()
        preset_row.addWidget(QLabel("Готовый стиль"))
        self.theme_combo = WheelSafeComboBox()
        self.theme_combo.setEditable(False)
        for label, value in (("Глубокая ночь", "dark"), ("Светлая", "light"), ("Neon", "neon"),
                             ("Emerald", "emerald"), ("Crimson", "crimson"), ("Ocean", "ocean"),
                             ("Мой стиль", "custom")):
            self.theme_combo.addItem(label, value)
        current_mode = str(self.settings.value("appearance/theme", "dark"))
        pos = self.theme_combo.findData(current_mode)
        self.theme_combo.setCurrentIndex(max(0, pos))
        self.theme_combo.currentIndexChanged.connect(self._appearance_preset_changed)
        preset_row.addWidget(self.theme_combo)
        preset_row.addStretch(1)
        appearance_box.addLayout(preset_row)

        self.appearance_color_buttons = {}
        color_grid = QGridLayout()
        color_grid.setHorizontalSpacing(14)
        color_grid.setVerticalSpacing(9)
        for index, (key, label) in enumerate(COLOR_LABELS.items()):
            row, col = divmod(index, 2)
            holder = QWidget()
            h = QHBoxLayout(holder)
            h.setContentsMargins(0, 0, 0, 0)
            h.addWidget(QLabel(label), 1)
            button = QPushButton(self.appearance_palette.get(key, "#000000"))
            button.setObjectName("ColorButton")
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(lambda checked=False, token=key: self._choose_appearance_color(token))
            self.appearance_color_buttons[key] = button
            h.addWidget(button)
            color_grid.addWidget(holder, row, col)
        appearance_box.addLayout(color_grid)

        self.appearance_sliders = {}
        sliders_grid = QGridLayout()
        sliders_grid.setHorizontalSpacing(14)
        sliders_grid.setVerticalSpacing(8)
        slider_specs = (
            ("window_radius", "Скругление окна", 0, 36),
            ("card_radius", "Скругление карточек", 0, 32),
            ("button_radius", "Скругление кнопок", 0, 28),
            ("control_radius", "Скругление полей", 0, 24),
            ("density", "Плотность интерфейса (%)", 75, 130),
            ("sidebar_width", "Ширина боковой панели", 190, 330),
            ("titlebar_height", "Высота верхней панели", 48, 100),
            ("shadow_strength", "Сила теней (%)", 0, 100),
            ("panel_opacity", "Непрозрачность панелей (%)", 35, 100),
        )
        for index, (key, label, minimum, maximum) in enumerate(slider_specs):
            row, col = divmod(index, 2)
            holder = QWidget()
            v = QVBoxLayout(holder)
            v.setContentsMargins(0, 0, 0, 0)
            line = QHBoxLayout()
            line.addWidget(QLabel(label), 1)
            value_label = QLabel(str(self.appearance_geometry.get(key, minimum)))
            value_label.setObjectName("Muted")
            line.addWidget(value_label)
            slider = WheelSafeSlider(Qt.Horizontal)
            slider.setRange(minimum, maximum)
            slider.setValue(int(self.appearance_geometry.get(key, minimum)))
            slider.valueChanged.connect(
                lambda value, k=key, output=value_label: self._appearance_slider_changed(k, value, output))
            slider.sliderReleased.connect(self._appearance_adjusted)
            v.addLayout(line)
            v.addWidget(slider)
            self.appearance_sliders[key] = slider
            sliders_grid.addWidget(holder, row, col)
        appearance_box.addLayout(sliders_grid)
        opacity_note = QLabel("Непрозрачность относится к внутренним карточкам. Само окно FiercyLauncher остаётся полностью непрозрачным.")
        opacity_note.setObjectName("Muted")
        opacity_note.setWordWrap(True)
        appearance_box.addWidget(opacity_note)

        options_row = QHBoxLayout()
        self.gradient_check = QCheckBox("Градиентные кнопки")
        self.gradient_check.setChecked(bool(self.appearance_geometry.get("gradients", True)))
        self.gradient_check.toggled.connect(self._appearance_adjusted)
        options_row.addWidget(self.gradient_check)
        self.background_gradient_check = QCheckBox("Градиент фона")
        self.background_gradient_check.setChecked(bool(self.appearance_geometry.get("background_gradient", True)))
        self.background_gradient_check.toggled.connect(self._appearance_adjusted)
        options_row.addWidget(self.background_gradient_check)
        self.shadows_check = QCheckBox("Тени карточек")
        self.shadows_check.setChecked(bool(self.appearance_geometry.get("shadows", True)))
        self.shadows_check.toggled.connect(self._appearance_adjusted)
        options_row.addWidget(self.shadows_check)
        self.low_effects_check = QCheckBox("Режим слабого ПК")
        self.low_effects_check.setChecked(bool(self.appearance_geometry.get("low_effects", True)))
        self.low_effects_check.toggled.connect(self._appearance_adjusted)
        options_row.addWidget(self.low_effects_check)
        options_row.addStretch(1)
        appearance_box.addLayout(options_row)

        wallpaper_row = QHBoxLayout()
        wallpaper_row.addWidget(QLabel("Фоновое изображение"))
        self.background_image_label = QLabel("Стандартный фон Fiercy")
        self.background_image_label.setObjectName("Muted")
        self.background_image_label.setWordWrap(True)
        wallpaper_row.addWidget(self.background_image_label, 1)
        choose_background = self._button("Выбрать изображение")
        choose_background.clicked.connect(self.choose_background_image)
        wallpaper_row.addWidget(choose_background)
        clear_background = self._button("Убрать фото", danger=True)
        clear_background.clicked.connect(self.clear_background_image)
        wallpaper_row.addWidget(clear_background)
        appearance_box.addLayout(wallpaper_row)

        font_row = QHBoxLayout()
        font_row.addWidget(QLabel("Шрифт интерфейса"))
        self.font_combo = WheelSafeComboBox()
        self.font_combo.setEditable(False)
        self.font_combo.setMinimumWidth(240)
        self.font_combo.addItems(sorted(set(QFontDatabase().families()), key=str.casefold))
        wanted_font = str(self.appearance_geometry.get("font_family", "Segoe UI"))
        font_index = self.font_combo.findText(wanted_font, Qt.MatchFixedString)
        if font_index < 0:
            self.font_combo.addItem(wanted_font)
            font_index = self.font_combo.findText(wanted_font, Qt.MatchFixedString)
        self.font_combo.setCurrentIndex(max(0, font_index))
        self.font_combo.currentIndexChanged.connect(lambda _index: self._appearance_adjusted())
        font_row.addWidget(self.font_combo)
        font_row.addStretch(1)
        appearance_box.addLayout(font_row)

        action_row = QHBoxLayout()
        reset_appearance = self._button("Сбросить стиль")
        reset_appearance.clicked.connect(self._reset_appearance)
        action_row.addWidget(reset_appearance)
        action_row.addStretch(1)
        appearance_box.addLayout(action_row)
        add_card(appearance_layout, appearance_card, 2, "внешний вид тема стиль цвета акцент градиент скругление плотность фон изображение wallpaper шрифт opacity тени")

        # ── Controls and hotkeys ──────────────────────────────────────────
        hotkeys_card, hotkeys_box = self._section_card(
            "Горячие клавиши",
            "Esc закрывает открытые панели, боковая кнопка мыши «Назад» возвращает на предыдущий экран. Дополнительные сочетания можно переназначить."
        )
        self.hotkeys_enabled_check = QCheckBox("Включить горячие клавиши")
        self.hotkeys_enabled_check.setChecked(self.settings.value("hotkeys/enabled", True, type=bool))
        hotkeys_box.addWidget(self.hotkeys_enabled_check)
        self.advanced_hotkeys_check = QCheckBox("Включить расширенные горячие клавиши и их настройку")
        self.advanced_hotkeys_check.setChecked(self.settings.value("hotkeys/advanced", False, type=bool))
        self.advanced_hotkeys_check.setEnabled(self.hotkeys_enabled_check.isChecked())
        hotkeys_box.addWidget(self.advanced_hotkeys_check)
        hotkey_specs = (
            ("page_game", "Открыть раздел «Игра»", "Ctrl+1"),
            ("page_mods", "Открыть раздел «Моды и сборки»", "Ctrl+2"),
            ("page_city", "Открыть раздел «FiercyCity»", "Ctrl+3"),
            ("page_settings", "Открыть раздел «Настройки»", "Ctrl+4"),
            ("page_updates", "Открыть раздел «Обновления и логи»", "Ctrl+5"),
            ("launch", "Запустить выбранную игру", "F5"),
            ("downloads", "Открыть центр загрузок", "Ctrl+J"),
            ("notifications", "Открыть уведомления", "Ctrl+Shift+N"),
            ("search", "Перейти к поиску модов", "Ctrl+F"),
            ("back", "Назад по разделам", "Alt+Left"),
            ("forward", "Вперёд по разделам", "Alt+Right"),
        )
        hotkeys_grid = QGridLayout()
        hotkeys_grid.setHorizontalSpacing(14)
        hotkeys_grid.setVerticalSpacing(8)
        self.hotkey_edits = {}
        for index, (key, label, default_sequence) in enumerate(hotkey_specs):
            row, column = divmod(index, 2)
            holder = QWidget()
            holder_layout = QVBoxLayout(holder)
            holder_layout.setContentsMargins(0, 0, 0, 0)
            holder_layout.setSpacing(3)
            holder_layout.addWidget(QLabel(label))
            editor = QKeySequenceEdit()
            stored = str(self.settings.value(f"hotkeys/{key}", default_sequence))
            editor.setKeySequence(QKeySequence(stored))
            editor.setToolTip("Кликни по полю и нажми новое сочетание клавиш. Пустое поле отключает действие.")
            editor.setEnabled(self.hotkeys_enabled_check.isChecked() and self.advanced_hotkeys_check.isChecked())
            editor.keySequenceChanged.connect(self._hotkey_key_changed)
            self.hotkey_edits[key] = editor
            holder_layout.addWidget(editor)
            hotkeys_grid.addWidget(holder, row, column)
        hotkeys_box.addLayout(hotkeys_grid)
        self.hotkeys_enabled_check.toggled.connect(self._hotkeys_master_changed)
        self.advanced_hotkeys_check.toggled.connect(self._hotkeys_advanced_changed)
        add_card(controls_layout, hotkeys_card, 3, "горячие клавиши клавиатура управление сочетания ctrl esc мышь")

        for tab_index in range(self.settings_tabs.count()):
            empty = QLabel("Ничего не найдено в этой категории. Измени поисковый запрос.")
            empty.setObjectName("Muted")
            empty.setAlignment(Qt.AlignCenter)
            self.settings_tabs.widget(tab_index).layout().addWidget(empty)
            empty.hide()
            self._settings_search_empty.append(empty)
            self.settings_tabs.widget(tab_index).layout().addStretch(1)

        save_row = QHBoxLayout()
        self.settings_dirty_label = QLabel("Все настройки сохранены")
        self.settings_dirty_label.setObjectName("Muted")
        save_row.addWidget(self.settings_dirty_label)
        save_row.addStretch(1)
        self.save_settings_button = self._button("Сохранить все настройки", primary=True)
        self.save_settings_button.clicked.connect(self.save_settings)
        save_row.addWidget(self.save_settings_button)
        outer_layout.addLayout(save_row)
        self._refresh_appearance_color_buttons()
        self._refresh_background_image_preview()
        return scroll

    def _filter_settings_cards(self, text: str) -> None:
        query = " ".join(str(text or "").casefold().split())
        matches_by_tab = [False] * (self.settings_tabs.count() if hasattr(self, "settings_tabs") else 0)
        for card, tab_index, keywords in getattr(self, "_settings_search_targets", []):
            matches = not query or query in keywords
            card.setVisible(matches)
            if matches and tab_index < len(matches_by_tab):
                matches_by_tab[tab_index] = True
        if not query:
            for label in getattr(self, "_settings_search_empty", []):
                label.hide()
            return
        for index, label in enumerate(getattr(self, "_settings_search_empty", [])):
            label.setVisible(index < len(matches_by_tab) and not matches_by_tab[index])
        match_tab = next((index for index, found in enumerate(matches_by_tab) if found), None)
        if match_tab is not None:
            self.settings_tabs.setCurrentIndex(match_tab)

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


    def _build_fiercycity_page(self):
        scroll, layout = self._scroll_page()
        layout.addWidget(self._heading(
            "FIERCY NETWORK", "FiercyCity",
            "Игровые сборки Fiercy. Установка, файлы и запуск собраны в одном месте."
        ))

        pack_card = self._card_widget(hero=True)
        pack_card.setObjectName("FiercyZombiCard")
        pack_layout = QVBoxLayout(pack_card)
        pack_layout.setContentsMargins(22, 20, 22, 20)
        pack_layout.setSpacing(16)

        intro_row = QHBoxLayout()
        intro_row.setSpacing(18)
        emblem = QLabel("FZ")
        emblem.setObjectName("FiercyZombiEmblem")
        emblem.setAlignment(Qt.AlignCenter)
        emblem.setFixedSize(92, 92)
        emblem.setStyleSheet(
            "QLabel#FiercyZombiEmblem { color:#fff; font-size:29px; font-weight:900; "
            "border-radius:20px; border:1px solid rgba(255,255,255,65); "
            "background: qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 #7d2939, stop:0.52 #d44c55, stop:1 #ef9b55); }"
        )
        intro_row.addWidget(emblem, 0, Qt.AlignTop)

        intro = QVBoxLayout()
        intro.setSpacing(7)
        title_row = QHBoxLayout()
        title_row.setSpacing(10)
        title = QLabel("FiercyZombi")
        title.setObjectName("HeroTitle")
        title_row.addWidget(title)
        official = QLabel("ОФИЦИАЛЬНАЯ СБОРКА")
        official.setObjectName("Pill")
        title_row.addWidget(official, 0, Qt.AlignVCenter)
        title_row.addStretch(1)
        intro.addLayout(title_row)

        description = QLabel(
            "Зомби-апокалипсис, огнестрельное оружие TACZ и выживание. "
            "После первой установки можно отдельно проверять обновления сборки: "
            "официальные моды и паки обновятся, а твои настройки, личные моды и ресурспаки останутся на месте."
        )
        description.setObjectName("HeroCopy")
        description.setWordWrap(True)
        description.setMinimumWidth(0)
        intro.addWidget(description)

        meta = QHBoxLayout()
        meta.setSpacing(7)
        for label_text in ("MINECRAFT 1.21.1", "NEOFORGE 21.1.268", "JAVA 21", "БЕЗОПАСНЫЕ ОБНОВЛЕНИЯ"):
            badge = QLabel(label_text)
            badge.setObjectName("StatusText")
            badge.setStyleSheet(
                "QLabel { padding:6px 9px; border-radius:9px; background:rgba(255,255,255,16); "
                "border:1px solid rgba(255,255,255,30); font-weight:800; }"
            )
            meta.addWidget(badge)
        meta.addStretch(1)
        intro.addLayout(meta)
        intro_row.addLayout(intro, 1)
        pack_layout.addLayout(intro_row)

        status_panel = QFrame()
        status_panel.setObjectName("FiercyPackStatusPanel")
        status_panel.setStyleSheet(
            "QFrame#FiercyPackStatusPanel { background:rgba(0,0,0,24); "
            "border:1px solid rgba(255,255,255,24); border-radius:12px; }"
        )
        status_layout = QVBoxLayout(status_panel)
        status_layout.setContentsMargins(14, 11, 14, 11)
        status_layout.setSpacing(7)
        status_heading = QLabel("СОСТОЯНИЕ СБОРКИ")
        status_heading.setObjectName("Eyebrow")
        status_layout.addWidget(status_heading)
        self.fiercyzombi_status = QLabel("Сборка ещё не установлена. Нажми «Установить сборку».")
        self.fiercyzombi_status.setObjectName("StatusText")
        self.fiercyzombi_status.setWordWrap(True)
        status_layout.addWidget(self.fiercyzombi_status)
        self.fiercyzombi_progress = QProgressBar()
        self.fiercyzombi_progress.setRange(0, 100)
        self.fiercyzombi_progress.setValue(0)
        self.fiercyzombi_progress.hide()
        status_layout.addWidget(self.fiercyzombi_progress)
        pack_layout.addWidget(status_panel)

        actions = QHBoxLayout()
        actions.setSpacing(9)
        self.fiercyzombi_install_button = self._button("↓  Установить сборку", primary=True)
        self.fiercyzombi_install_button.setMinimumHeight(44)
        self.fiercyzombi_install_button.clicked.connect(self.install_fiercyzombi)
        actions.addWidget(self.fiercyzombi_install_button)
        self.fiercyzombi_play_button = self._button("▶  Играть")
        self.fiercyzombi_play_button.setMinimumHeight(44)
        self.fiercyzombi_play_button.setEnabled(False)
        self.fiercyzombi_play_button.clicked.connect(self.play_fiercyzombi)
        actions.addWidget(self.fiercyzombi_play_button)
        self.fiercyzombi_reset_button = self._button("↺  Сбросить настройки", danger=True)
        self.fiercyzombi_reset_button.setMinimumHeight(44)
        self.fiercyzombi_reset_button.setEnabled(False)
        self.fiercyzombi_reset_button.setToolTip(
            "Вернуть config, defaultconfigs, kubejs и options.txt к исходным файлам сборки. "
            "Моды, ресурспаки и сохранения не затрагиваются."
        )
        self.fiercyzombi_reset_button.clicked.connect(self.reset_fiercyzombi_settings)
        actions.addWidget(self.fiercyzombi_reset_button)
        self.fiercyzombi_full_reset_button = self._button("⟲  Полный сброс сборки", danger=True)
        self.fiercyzombi_full_reset_button.setMinimumHeight(44)
        self.fiercyzombi_full_reset_button.setEnabled(False)
        self.fiercyzombi_full_reset_button.setToolTip(
            "Очищает mods, config, defaultconfigs, kubejs и options*.txt. "
            "Datapacks, TACZ, ресурспаки и шейдеры не очищаются целиком: обновляются только файлы из манифеста. "
            "Миры, Xaero и экспортированные карты сохраняются."
        )
        self.fiercyzombi_full_reset_button.clicked.connect(self.full_reset_fiercyzombi)
        actions.addWidget(self.fiercyzombi_full_reset_button)
        self.fiercyzombi_cancel_button = self._button("Отмена", danger=True)
        self.fiercyzombi_cancel_button.setMinimumHeight(44)
        self.fiercyzombi_cancel_button.hide()
        self.fiercyzombi_cancel_button.clicked.connect(self.cancel_fiercyzombi)
        actions.addWidget(self.fiercyzombi_cancel_button)
        actions.addStretch(1)
        pack_layout.addLayout(actions)
        layout.addWidget(pack_card)

        files_card = self._card_widget()
        files_card.setObjectName("FiercyFilesCard")
        files_row = QHBoxLayout(files_card)
        files_row.setContentsMargins(20, 18, 20, 18)
        files_row.setSpacing(16)
        files_info = QVBoxLayout()
        files_info.setSpacing(6)
        files_title = QLabel("ФАЙЛЫ СБОРКИ")
        files_title.setObjectName("SectionTitle")
        files_info.addWidget(files_title)
        files_description = QLabel(
            "Открой локальную папку FiercyZombi, чтобы управлять модами, конфигами, "
            "TACZ, ресурспаками, шейдерами и options.txt. Файлы сборки хранятся отдельно "
            "от других профилей Minecraft."
        )
        files_description.setObjectName("HeroCopy")
        files_description.setWordWrap(True)
        files_info.addWidget(files_description)
        self.fiercyzombi_folder_label = QLabel("Папка появится при первом открытии или установке сборки.")
        self.fiercyzombi_folder_label.setObjectName("Muted")
        self.fiercyzombi_folder_label.setWordWrap(True)
        files_info.addWidget(self.fiercyzombi_folder_label)
        files_row.addLayout(files_info, 1)
        open_folder = self._button("📁  Открыть папку сборки", primary=True)
        open_folder.setMinimumHeight(44)
        open_folder.clicked.connect(self.open_fiercyzombi_folder)
        files_row.addWidget(open_folder, 0, Qt.AlignVCenter)
        layout.addWidget(files_card)

        settings_note = QLabel(
            "Обычное обновление сохраняет локальные настройки. «Сбросить настройки» восстанавливает config, "
            "defaultconfigs, kubejs и options.txt. «Полный сброс» очищает mods, config, defaultconfigs, kubejs "
            "и options*.txt с резервной копией. Папки tacz, datapacks, resourcepacks и shaderpacks не стираются "
            "целиком: заменяются только файлы из манифеста, остальные сохраняются. Миры saves, xaero, "
            "резервные копии Xaero, map exports, screenshots и logs не затрагиваются."
        )
        settings_note.setObjectName("Muted")
        settings_note.setWordWrap(True)
        layout.addWidget(settings_note)
        layout.addStretch(1)
        return scroll

    # -------------------------- FiercyZombi GitHub pack --------------------------
    def _fiercyzombi_profile(self) -> dict:
        for profile in self.profile_manager.all():
            if str(profile.get("kind", "")) == PACK_ID or (
                    str(profile.get("modpack_source", "")).casefold() == "github:fiercyzombi"):
                return profile
        return {}

    def _refresh_fiercyzombi_card(self) -> None:
        if not hasattr(self, "fiercyzombi_status"):
            return
        profile = self._fiercyzombi_profile()
        installed = bool(profile and profile.get("installed_version_id"))
        if hasattr(self, "fiercyzombi_folder_label"):
            if profile and profile.get("id"):
                try:
                    folder = self.profile_manager.instance_dir(str(profile["id"]))
                    self.fiercyzombi_folder_label.setText(str(folder))
                    self.fiercyzombi_folder_label.setToolTip(str(folder))
                except Exception:
                    self.fiercyzombi_folder_label.setText("Папка профиля ещё не создана.")
            else:
                self.fiercyzombi_folder_label.setText("Папка появится при первом открытии или установке сборки.")
        busy = bool(self.fiercyzombi_worker and self.fiercyzombi_worker.isRunning())
        self.fiercyzombi_play_button.setEnabled(installed and not busy)
        self.fiercyzombi_reset_button.setEnabled(installed and not busy)
        self.fiercyzombi_full_reset_button.setEnabled(installed and not busy)
        self.fiercyzombi_install_button.setEnabled(not busy)
        self.fiercyzombi_cancel_button.setVisible(busy)
        if busy:
            self.fiercyzombi_install_button.setText(
                "ПОЛНЫЙ СБРОС…" if self._fiercyzombi_full_reset_active else
                ("СБРОС НАСТРОЕК…" if self._fiercyzombi_reset_active else
                 ("ПРОВЕРКА ОБНОВЛЕНИЙ…" if installed else "ПЕРВАЯ УСТАНОВКА…"))
            )
            return
        if installed:
            self.fiercyzombi_install_button.setText("↻  ПРОВЕРИТЬ ОБНОВЛЕНИЯ СБОРКИ")
            self.fiercyzombi_status.setText(self._fiercyzombi_status_message or (
                f"Установлена · Minecraft {profile.get('minecraft_version', PACK_DEFAULT_MINECRAFT)} · "
                f"NeoForge {profile.get('loader_version', PACK_DEFAULT_LOADER_VERSION)} · "
                "обязательные обновления проверяются перед запуском и устанавливаются автоматически. "
                "Личные настройки и дополнения сохраняются."
            ))
        else:
            self.fiercyzombi_install_button.setText("↓  УСТАНОВИТЬ FIERCYZOMBI")
            self._fiercyzombi_status_message = ""
            self.fiercyzombi_status.setText("Сборка ещё не установлена. Нажми «Установить FiercyZombi».")

    def _ensure_fiercyzombi_profile(self) -> dict:
        profile = self._fiercyzombi_profile()
        if profile:
            return profile
        profile = self.profile_manager.create(
            PACK_NAME,
            description="Официальная сборка FiercyZombi · Minecraft 1.21.1 NeoForge",
            kind=PACK_ID,
            minecraft_version=PACK_DEFAULT_MINECRAFT,
            loader=PACK_DEFAULT_LOADER,
            loader_version=PACK_DEFAULT_LOADER_VERSION,
            storage_root="shared",
            modpack_source="github:FiercyZombi",
            modpack_name=PACK_NAME,
        )
        self.active_profile_id = str(profile["id"])
        self.catalog_profile_id = str(profile["id"])
        self.settings.setValue("profiles/active", self.active_profile_id)
        self.settings.sync()
        self._refresh_profiles()
        self._refresh_installed_versions()
        return profile

    def open_fiercyzombi_folder(self) -> None:
        try:
            profile = self._fiercyzombi_profile() or self._ensure_fiercyzombi_profile()
            folder = self.profile_manager.instance_dir(str(profile["id"]))
            self._open_folder(folder)
            if hasattr(self, "fiercyzombi_folder_label"):
                self.fiercyzombi_folder_label.setText(str(folder))
                self.fiercyzombi_folder_label.setToolTip(str(folder))
        except Exception as exc:
            log.exception("Не удалось открыть папку FiercyZombi")
            self._notify("Не удалось открыть папку сборки", str(exc), "error")

    def install_fiercyzombi(self) -> None:
        profile = self._fiercyzombi_profile()
        if profile and profile.get("installed_version_id"):
            self._start_fiercyzombi_sync(
                profile, ensure_runtime=False, existing_install=True,
            )
            return
        self._start_fiercyzombi_sync(ensure_runtime=True, existing_install=False)

    def check_fiercyzombi(self) -> None:
        # Compatibility entry point: checking means reconciling official pack updates,
        # never resetting the player's settings.
        self.install_fiercyzombi()

    def reset_fiercyzombi_settings(self) -> None:
        profile = self._fiercyzombi_profile()
        if not profile or not profile.get("installed_version_id"):
            self._notify("Сборка ещё не установлена", "Сначала установи FiercyZombi.", "warning")
            return
        answer = QMessageBox.question(
            self,
            "Сброс настроек FiercyZombi",
            "Восстановить стандартные файлы настроек из GitHub?\n\n"
            "Будут заменены только файлы из config/, defaultconfigs/, kubejs/ и options.txt. "
            "Моды, TACZ-паки, ресурспаки, шейдеры, миры и сохранения не затрагиваются.\n\n"
            "Текущие изменения внутри этих файлов будут потеряны.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        self._fiercyzombi_status_message = ""
        self._start_fiercyzombi_sync(profile, ensure_runtime=False, reset_settings=True)

    def full_reset_fiercyzombi(self) -> None:
        profile = self._fiercyzombi_profile()
        if not profile or not profile.get("installed_version_id"):
            self._notify("Сборка ещё не установлена", "Сначала установи FiercyZombi.", "warning")
            return
        answer = QMessageBox.question(
            self,
            "Полный сброс FiercyZombi",
            "ВНИМАНИЕ: будет выполнен полный сброс основных файлов FiercyZombi с GitHub.\n\n"
            "Будут очищены mods, config, defaultconfigs, kubejs и файлы options*.txt. Личные файлы внутри этих "
            "четырёх папок тоже будут заменены/удалены, но сначала попадут в резервную копию.\n\n"
            "Папки tacz, datapacks, resourcepacks и shaderpacks НЕ очищаются целиком: файлы, которые есть "
            "в текущем манифесте, обновятся по своим путям, остальные файлы сохранятся.\n\n"
            "Миры saves, папка xaero и резервные копии waypoint, map exports, screenshots, logs и другие "
            "корневые папки не затрагиваются.\n\n"
            "Перед очисткой лаунчер создаст полную резервную копию. Продолжить?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        self._fiercyzombi_status_message = ""
        self._start_fiercyzombi_sync(
            profile, ensure_runtime=False, existing_install=True, full_reset=True,
            require_fresh_manifest=True,
        )

    def play_fiercyzombi(self) -> None:
        profile = self._fiercyzombi_profile()
        if not profile or not profile.get("installed_version_id"):
            self._notify("FiercyZombi ещё не установлена", "Сначала установи сборку.", "warning")
            return
        if self.maintenance_mode or self.minimum_version_block:
            self._notify("Запуск временно недоступен", self._policy_message(), "warning", 6500)
            return
        account = self._build_launch_account()
        if account:
            self._launch_fiercyzombi_profile(profile, account, self.fiercyzombi_play_button)

    def _launch_fiercyzombi_profile(self, profile: dict, account: dict, button: QPushButton) -> None:
        """Verify mandatory pack updates online and install them before every launch."""
        installed_id = str(profile.get("installed_version_id") or "").strip()
        installed_loader = str(profile.get("loader_version") or "").strip()
        expected_id = f"neoforge-{PACK_DEFAULT_LOADER_VERSION}"
        version_json = self.game_root / "versions" / expected_id / f"{expected_id}.json"
        runtime_valid = False
        try:
            actual_id = find_installed_neoforge_version(
                self.game_root, PACK_DEFAULT_MINECRAFT, PACK_DEFAULT_LOADER_VERSION
            )
            runtime_valid = (
                actual_id == expected_id
                and version_json.is_file()
                and installed_id == expected_id
                and installed_loader == PACK_DEFAULT_LOADER_VERSION
            )
        except Exception as exc:
            log.warning("FiercyZombi NeoForge runtime needs repair before launch: %s", exc)

        # Launch is deliberately gated by an online manifest check. If GitHub
        # cannot confirm the latest revision, the worker fails and the game is
        # not started. If a newer revision exists, managed official mods/TACZ
        # are updated first; local settings and user-owned files stay protected
        # by the SHA-256 ownership policy.
        self._start_fiercyzombi_sync(
            profile, launch_after=(account, button),
            ensure_runtime=not runtime_valid, existing_install=True,
            runtime_only=False, require_fresh_manifest=True,
        )

    def _start_fiercyzombi_sync(self, profile: dict | None = None, launch_after=None,
                                ensure_runtime: bool = True, existing_install: bool | None = None,
                                reset_settings: bool = False, full_reset: bool = False,
                                runtime_only: bool = False, require_fresh_manifest: bool = False) -> None:
        if self.fiercyzombi_worker and self.fiercyzombi_worker.isRunning():
            self._notify("FiercyZombi уже обрабатывается", "Дождись завершения текущей операции.", "info")
            return
        try:
            profile = profile or self._ensure_fiercyzombi_profile()
            profile_id = str(profile["id"])
            instance_dir = self.profile_manager.instance_dir(profile_id)
            control = DownloadTaskControl()
            task_id = "fiercyzombi-" + uuid.uuid4().hex
            if existing_install is None:
                existing_install = bool(profile.get("installed_version_id"))
            worker = FiercyPackSyncWorker(
                self.game_root, instance_dir,
                str(self.settings.value("game/java_path", "")),
                self.settings.value("game/auto_java", True, type=bool),
                download_control=control,
                # The shared launcher cap was throttling each modpack file
                # (and split its small 1 MB/s budget across concurrent files).
                # FiercyZombi uses one file at a time at full available speed.
                rate_limiter=None,
                ensure_runtime=False if reset_settings else ensure_runtime,
                existing_install=bool(existing_install),
                reset_settings=reset_settings,
                full_reset=full_reset,
                runtime_only=runtime_only,
                require_fresh_manifest=require_fresh_manifest,
                parent=self,
            )
            self.fiercyzombi_worker = worker
            self.fiercyzombi_profile_id = profile_id
            self.fiercyzombi_task_id = task_id
            self._fiercyzombi_launch_after_sync = launch_after
            self._fiercyzombi_reset_active = bool(reset_settings)
            self._fiercyzombi_full_reset_active = bool(full_reset)
            self._fiercyzombi_status_message = ""
            self._register_download_task(
                task_id,
                "FiercyZombi · полный сброс" if full_reset else
                ("FiercyZombi · сброс настроек" if reset_settings else
                ("FiercyZombi · обязательная проверка перед запуском" if require_fresh_manifest else
                 ("FiercyZombi · восстановление NeoForge" if runtime_only else
                  ("FiercyZombi · проверка обновлений" if existing_install else "FiercyZombi · первая установка")))),
                ("Сброс mods/config/defaultconfigs/kubejs и options с резервной копией; карты и дополнительные папки сохраняются."
                 if full_reset else
                ("Восстановление config/defaultconfigs/kubejs/options.txt; моды не меняются."
                 if reset_settings else
                 ("Восстановление только Minecraft / NeoForge. Файлы модпака и настройки не проверяются."
                  if runtime_only else
                 ("Проверка обновлений официальных файлов. Изменённые и добавленные пользователем файлы сохраняются."
                  if existing_install else "Minecraft 1.21.1 · NeoForge · первая установка файлов")))),
                control=control, worker=worker, state="downloading",
            )
            worker.progress.connect(self._fiercyzombi_progress)
            worker.completed.connect(self._fiercyzombi_completed)
            worker.failed.connect(self._fiercyzombi_failed)
            worker.cancelled.connect(self._fiercyzombi_cancelled)
            worker.finished.connect(self._fiercyzombi_worker_finished)
            self._retain_worker(worker)
            self.fiercyzombi_progress.setValue(0)
            self.fiercyzombi_progress.show()
            self.fiercyzombi_status.setText(
                "Создаём резервную копию и полностью переустанавливаем файлы сборки…" if full_reset else
                ("Загрузка исходных настроек из GitHub…" if reset_settings else
                ("Проверяем обязательные обновления перед запуском…" if require_fresh_manifest else
                 ("Восстановление Minecraft / NeoForge…" if runtime_only else
                  ("Проверка обновлений FiercyZombi…" if existing_install else "Первая установка FiercyZombi…"))))
            )
            self._set_status(
                "полный сброс FiercyZombi" if full_reset else
                ("сброс настроек FiercyZombi" if reset_settings else
                ("обязательная проверка FiercyZombi перед запуском" if require_fresh_manifest else
                 ("восстановление NeoForge FiercyZombi" if runtime_only else
                  ("обновление FiercyZombi" if existing_install else "установка FiercyZombi"))))
            )
            worker.start()
            self._refresh_fiercyzombi_card()
        except Exception as exc:
            log.exception("Не удалось подготовить FiercyZombi")
            self._notify("Не удалось подготовить FiercyZombi", str(exc), "error", 8000)

    def _fiercyzombi_progress(self, percent: int, message: str) -> None:
        if percent >= 0:
            self.fiercyzombi_progress.setValue(percent)
        self.fiercyzombi_status.setText(str(message)[:300])
        if self.fiercyzombi_task_id:
            self._update_download_task(
                self.fiercyzombi_task_id,
                state="downloading",
                progress=max(-1, int(percent)),
                details=str(message)[:260],
                speed_label=(re.search(r"([0-9.,]+)\s*МБ/с", str(message)).group(1) + " МБ/с"
                             if re.search(r"([0-9.,]+)\s*МБ/с", str(message)) else ""),
            )

    def _fiercyzombi_completed(self, result: dict) -> None:
        profile_id = self.fiercyzombi_profile_id
        try:
            profile = self.profile_manager.get(profile_id)
            if profile and not result.get("settings_reset"):
                update_values = {"modpack_name": PACK_NAME}
                if result.get("loader_version"):
                    update_values["loader_version"] = str(result["loader_version"])
                if result.get("installed_version_id"):
                    update_values["installed_version_id"] = str(result["installed_version_id"])
                self.profile_manager.update(profile_id, **update_values)
            if self.fiercyzombi_task_id:
                if result.get("runtime_repaired_only"):
                    details = "Minecraft / NeoForge восстановлен. Файлы сборки не менялись."
                elif result.get("full_reset"):
                    details = f"Полный сброс: заново загружено файлов {result.get('files_downloaded', 0)} · резервная копия создана."
                elif result.get("settings_reset"):
                    details = f"Настроек восстановлено: {result.get('settings_files_reset', 0)} · удалено устаревших: {result.get('files_removed', 0)}"
                else:
                    details = (
                        f"Скачано: {result.get('files_downloaded', 0)} · заменено: {result.get('files_updated', 0)} · "
                        f"удалено: {result.get('files_removed', 0)} · сохранено пользовательских: {result.get('files_preserved', 0)}"
                    )
                self._update_download_task(
                    self.fiercyzombi_task_id, state="completed", progress=100,
                    details=details, speed_label="",
                )
            self._refresh_profiles()
            self._refresh_installed_versions()
            if profile_id == self.active_profile_id:
                self._refresh_mod_list()
            if profile_id == self.catalog_profile_id:
                self._refresh_catalog_project_states()
            self.fiercyzombi_progress.setValue(100)
            self.fiercyzombi_progress.hide()
            if result.get("runtime_repaired_only"):
                self._fiercyzombi_status_message = "Minecraft / NeoForge восстановлен. Файлы сборки и пользовательские настройки не менялись."
                self._notify(
                    "Игровое окружение восстановлено",
                    "Minecraft / NeoForge готовы к запуску. GitHub-манифест и файлы модпака не затрагивались.",
                    "success",
                )
            elif result.get("full_reset"):
                self._fiercyzombi_status_message = (
                    f"Полный сброс завершён · загружено файлов: {result.get('files_downloaded', 0)}. "
                    f"Резервная копия: {result.get('backup_directory', '')}"
                )
                self._notify(
                    "Полный сброс FiercyZombi завершён",
                    f"Официальная сборка загружена заново ({result.get('files_downloaded', 0)} файлов). "
                    f"Резервная копия находится здесь:\n{result.get('backup_directory', '')}",
                    "success", 10000,
                )
            elif result.get("settings_reset"):
                self._fiercyzombi_status_message = (
                    f"Настройки восстановлены · файлов: {result.get('settings_files_reset', 0)} · "
                    f"удалено устаревших: {result.get('files_removed', 0)}. Резервные копии сохранены."
                )
                self._notify(
                    "Настройки FiercyZombi сброшены",
                    f"Восстановлено файлов: {result.get('settings_files_reset', 0)}. "
                    f"Устаревших файлов настроек удалено: {result.get('files_removed', 0)}. "
                    "Моды, ресурспаки и сохранения не затронуты.",
                    "success",
                )
            elif not result.get("runtime_repaired_only"):
                self._fiercyzombi_status_message = (
                    f"Проверено · скачано {result.get('files_downloaded', 0)} · "
                    f"обновлено {result.get('files_updated', 0)} · удалено {result.get('files_removed', 0)} · "
                    f"сохранено пользовательских файлов {result.get('files_preserved', 0)}."
                )
                if result.get("manifest_stale"):
                    self._notify(
                        "FiercyZombi проверена по кэшированному манифесту",
                        str(result.get("manifest_warning") or "GitHub временно недоступен."),
                        "warning", 8000,
                    )
                elif result.get("installation_already_complete"):
                    self._notify("Обновлений FiercyZombi нет", "Сборка уже соответствует последнему манифесту. Личные файлы не затронуты.", "success")
                else:
                    self._notify(
                        "Обновление FiercyZombi завершено",
                        f"Новых файлов: {result.get('files_downloaded', 0)} · "
                        f"обновлено: {result.get('files_updated', 0)} · удалено: {result.get('files_removed', 0)}. "
                        f"Пользовательские изменения сохранены: {result.get('files_preserved', 0)}.",
                        "success",
                    )
            launch_after = self._fiercyzombi_launch_after_sync
            if launch_after and profile:
                account, button = launch_after
                self._start_launch(
                    str(result.get("installed_version_id") or profile.get("installed_version_id")),
                    self.game_root,
                    self.profile_manager.instance_dir(profile_id),
                    account, button,
                )
        except Exception as exc:
            log.exception("Не удалось завершить синхронизацию FiercyZombi")
            self._notify("Ошибка подготовки FiercyZombi", str(exc), "error", 8000)
        finally:
            self.fiercyzombi_task_id = ""
            self.fiercyzombi_profile_id = ""
            self._fiercyzombi_launch_after_sync = None
            self._fiercyzombi_reset_active = False
            self._fiercyzombi_full_reset_active = False
            self.fiercyzombi_progress.hide()
            self._refresh_fiercyzombi_card()

    def _fiercyzombi_failed(self, message: str) -> None:
        if self.fiercyzombi_task_id:
            self._update_download_task(self.fiercyzombi_task_id, state="failed", details=str(message)[:260], speed_label="")
        self._fiercyzombi_status_message = "Последняя операция завершилась ошибкой. Подробности в уведомлениях и логах."
        self.fiercyzombi_status.setText(self._fiercyzombi_status_message)
        self.fiercyzombi_progress.hide()
        self._notify("Ошибка FiercyZombi", str(message), "error", 9000)
        self.fiercyzombi_task_id = ""
        self.fiercyzombi_profile_id = ""
        self._fiercyzombi_launch_after_sync = None
        self._fiercyzombi_reset_active = False
        self._fiercyzombi_full_reset_active = False
        self._refresh_fiercyzombi_card()

    def _fiercyzombi_cancelled(self) -> None:
        if self.fiercyzombi_task_id:
            self._update_download_task(self.fiercyzombi_task_id, state="cancelled", details="Операция отменена пользователем.", speed_label="")
        self._fiercyzombi_status_message = "Операция отменена. Незавершённые временные файлы удалены."
        self.fiercyzombi_status.setText(self._fiercyzombi_status_message)
        self.fiercyzombi_progress.hide()
        self.fiercyzombi_task_id = ""
        self.fiercyzombi_profile_id = ""
        self._fiercyzombi_launch_after_sync = None
        self._fiercyzombi_reset_active = False
        self._fiercyzombi_full_reset_active = False
        self._refresh_fiercyzombi_card()

    def cancel_fiercyzombi(self) -> None:
        if self.fiercyzombi_worker and self.fiercyzombi_worker.isRunning():
            self.fiercyzombi_worker.cancel()
            if self.fiercyzombi_task_id:
                self._update_download_task(self.fiercyzombi_task_id, state="cancelling", details="Отменяем операцию…")

    def _fiercyzombi_worker_finished(self) -> None:
        worker = self.sender()
        if worker is self.fiercyzombi_worker:
            self.fiercyzombi_worker = None
        self._refresh_fiercyzombi_card()

    def _build_updates_page(self):
        scroll, layout = self._scroll_page()
        layout.addWidget(self._heading("ОБНОВЛЕНИЯ И ДИАГНОСТИКА", "Обновления и логи",
                                       "Проверяй новую версию лаунчера и просматривай журналы работы."))
        update_card, update_box = self._section_card("Обновление лаунчера")
        self.update_status = QLabel("Проверка ещё не выполнялась.")
        self.update_status.setObjectName("StatusText")
        update_box.addWidget(self.update_status)
        self.update_progress = QProgressBar()
        self.update_progress.setRange(0, 100)
        self.update_progress.hide()
        update_box.addWidget(self.update_progress)
        update_buttons = QHBoxLayout()
        self.check_updates_button = self._button("Проверить GitHub Releases", primary=True)
        self.check_updates_button.clicked.connect(lambda: self.check_updates(silent=False))
        update_buttons.addWidget(self.check_updates_button)
        self.cancel_download_button = self._button("Отменить загрузку", danger=True)
        self.cancel_download_button.clicked.connect(self.cancel_update_download)
        self.cancel_download_button.hide()
        update_buttons.addWidget(self.cancel_download_button)
        self.release_page_button = self._button("Открыть Releases")
        self.release_page_button.clicked.connect(lambda: QDesktopServices.openUrl(
            QUrl(f"https://github.com/{__import__('version').GITHUB_REPOSITORY}/releases")))
        update_buttons.addWidget(self.release_page_button)
        update_box.addLayout(update_buttons)
        layout.addWidget(update_card)

        logs_card, logs_box = self._section_card("Последние строки лога")
        self.log_tabs = QTabWidget()
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.game_log_view = QPlainTextEdit()
        self.game_log_view.setReadOnly(True)
        for viewer in (self.log_view, self.game_log_view):
            viewer.setMinimumHeight(210)
        self.log_tabs.addTab(self.log_view, "Лаунчер")
        self.log_tabs.addTab(self.game_log_view, "Minecraft")
        logs_box.addWidget(self.log_tabs)
        log_buttons = QHBoxLayout()
        open_logs = self._button("Логи лаунчера")
        open_logs.clicked.connect(self.open_log_folder)
        log_buttons.addWidget(open_logs)
        open_game_logs = self._button("Логи Minecraft")
        open_game_logs.clicked.connect(self.open_game_logs_folder)
        log_buttons.addWidget(open_game_logs)
        clear_view = self._button("Очистить просмотр")
        clear_view.clicked.connect(lambda: (self.log_view.clear(), self.game_log_view.clear()))
        log_buttons.addWidget(clear_view)
        log_buttons.addStretch(1)
        logs_box.addLayout(log_buttons)
        layout.addWidget(logs_card)
        layout.addStretch(1)
        return scroll

    def _load_notification_history(self) -> list[dict]:
        try:
            raw = self.settings.value("notifications/history", "[]")
            records = json.loads(str(raw or "[]"))
            if isinstance(records, list):
                return [dict(item) for item in records[-100:] if isinstance(item, dict)]
        except (TypeError, ValueError):
            log.warning("История уведомлений повреждена; будет создана новая.")
        return []

    def _load_notification_filters(self) -> dict:
        defaults = {"info": True, "success": True, "warning": True, "error": True}
        try:
            raw = self.settings.value("notifications/filters", "")
            saved = json.loads(str(raw)) if raw else {}
            if isinstance(saved, dict):
                defaults.update({key: bool(saved.get(key, True)) for key in defaults})
        except (TypeError, ValueError):
            pass
        return defaults

    def _persist_notifications(self) -> None:
        self.settings.setValue("notifications/history", json.dumps(self._notifications[-100:], ensure_ascii=False))
        self.settings.sync()

    def _update_notification_counter(self) -> None:
        unread = sum(1 for item in self._notifications
                     if not item.get("read", False)
                     and self._notification_filters.get(str(item.get("kind", "info")), True))
        if hasattr(self, "title_bar"):
            self.title_bar.notifications_button.setText(f"🔔  {unread}")
            self.title_bar.notifications_button.setToolTip(f"История уведомлений · непрочитано: {unread}")

    def _refresh_notifications(self) -> None:
        if hasattr(self, "activity_drawer"):
            self.activity_drawer.update_notifications(self._notifications)
        self._update_notification_counter()

    def _set_notification_filters(self, filters: dict) -> None:
        self._notification_filters = {key: bool(filters.get(key, True))
                                      for key in ("info", "success", "warning", "error")}
        self.settings.setValue("notifications/filters", json.dumps(self._notification_filters))
        self.settings.sync()
        self._refresh_notifications()

    def _mark_notification_read(self, notification_id: str) -> None:
        changed = False
        for item in self._notifications:
            if str(item.get("id", "")) == str(notification_id) and not item.get("read", False):
                item["read"] = True
                changed = True
                break
        if changed:
            self._persist_notifications()
            self._refresh_notifications()

    def _clear_read_notifications(self) -> None:
        before = len(self._notifications)
        self._notifications = [item for item in self._notifications if not item.get("read", False)]
        if len(self._notifications) != before:
            self._persist_notifications()
            self._refresh_notifications()

    def toggle_downloads(self) -> None:
        if not hasattr(self, "activity_drawer"):
            return
        if self.activity_drawer.isVisible() and self.activity_drawer.pages.currentIndex() == 0:
            self.activity_drawer.hide()
            return
        self._position_activity_drawer()
        self.activity_drawer.show_downloads()
        self._refresh_activity_drawer()

    def toggle_notifications(self) -> None:
        if not hasattr(self, "activity_drawer"):
            return
        if self.activity_drawer.isVisible() and self.activity_drawer.pages.currentIndex() == 1:
            self.activity_drawer.hide()
            return
        self._position_activity_drawer()
        self.activity_drawer.show_notifications()
        self._refresh_notifications()

    def _position_activity_drawer(self) -> None:
        drawer = getattr(self, "activity_drawer", None)
        if drawer is None:
            return
        parent = self.window_root
        width = min(408, max(300, parent.width() - 24))
        drawer.setFixedWidth(width)
        drawer.setFixedHeight(max(240, parent.height() - 24))
        drawer.move(max(12, parent.width() - width - 12), 12)

    def _schedule_activity_refresh(self) -> None:
        if hasattr(self, "_activity_refresh_timer") and not self._activity_refresh_timer.isActive():
            self._activity_refresh_timer.start()

    def _refresh_activity_drawer(self) -> None:
        drawer = getattr(self, "activity_drawer", None)
        if drawer is None:
            return
        safe_tasks = []
        for task in self._download_tasks.values():
            safe_tasks.append({key: value for key, value in task.items()
                               if key not in {"control", "worker", "cancel_callback"}})
        drawer.update_downloads(safe_tasks)
        active = sum(1 for item in safe_tasks if item.get("state") in {"queued", "downloading", "paused", "cancelling"})
        if hasattr(self, "downloads_button"):
            self.downloads_button.setText(f"↓    Загрузки  ·  {active}" if active else "↓    Загрузки")
        self._update_notification_counter()
        if drawer.isVisible():
            self._position_activity_drawer()

    def _register_download_task(self, task_id: str, title: str, details: str = "",
                                control=None, worker=None, cancel_callback=None, state: str = "queued") -> None:
        self._download_tasks[str(task_id)] = {
            "id": str(task_id), "title": str(title), "details": str(details),
            "state": state, "state_label": {"queued": "В очереди", "downloading": "Скачивается"}.get(state, state),
            "progress": -1, "speed_label": "", "can_pause": bool(control is not None),
            "control": control, "worker": worker, "cancel_callback": cancel_callback,
        }
        if worker is not None:
            self._download_task_workers[str(task_id)] = worker
        self._schedule_activity_refresh()

    def _update_download_task(self, task_id: str, **changes) -> None:
        task = self._download_tasks.get(str(task_id))
        if task is None:
            return
        task.update(changes)
        labels = {"queued": "В очереди", "downloading": "Скачивается", "paused": "На паузе",
                  "cancelling": "Останавливается", "completed": "Готово", "failed": "Ошибка",
                  "cancelled": "Отменено"}
        task["state_label"] = labels.get(task.get("state"), str(task.get("state", "")))
        if task.get("state") in {"completed", "failed", "cancelled"}:
            task["can_pause"] = False
            task["worker"] = None
            task["control"] = None
            task["cancel_callback"] = None
            self._download_task_workers.pop(str(task_id), None)
        self._schedule_activity_refresh()

    def _parse_download_progress(self, task_id: str, message: str, percent: int = -1) -> None:
        text = str(message or "")
        state = self._download_tasks.get(str(task_id), {}).get("state", "downloading")
        match = re.search(r"(?P<pct>\d{1,3})%\s*·\s*(?P<done>[\d.,]+)\s*/\s*(?P<total>[\d.,]+)\s*МБ.*?(?P<speed>[\d.,]+)\s*МБ/с", text)
        speed_match = re.search(r"(?P<speed>[\d.,]+)\s*МБ/с", text)
        if match:
            parsed_pct = int(match.group("pct"))
            speed = match.group("speed").replace(",", ".")
            details = text[:260]
            self._update_download_task(task_id, progress=parsed_pct, details=details,
                                      speed_label=f"{speed} МБ/с")
        else:
            speed_label = f"{speed_match.group('speed').replace(',', '.')} МБ/с" if speed_match else ""
            self._update_download_task(task_id, progress=max(-1, min(100, int(percent))),
                                      details=text[:260], speed_label=speed_label)
        if state == "paused":
            self._update_download_task(task_id, state="paused")

    def _set_download_speed_limit(self, megabytes_per_second: int) -> None:
        limit = max(0, min(1000, int(megabytes_per_second or 0)))
        self.download_rate_limiter.set_limit_mbps(limit)
        self.settings.setValue("downloads/max_speed_mbps", limit)
        self.settings.sync()
        log.info("Ограничение скорости загрузки: %s", "без лимита" if limit == 0 else f"{limit} МБ/с")

    def pause_download_task(self, task_id: str) -> None:
        task = self._download_tasks.get(str(task_id))
        if not task or task.get("state") not in {"downloading", "paused"}:
            return
        control = task.get("control")
        worker = task.get("worker")
        if task.get("state") == "paused":
            if control is not None:
                control.resume()
            elif worker is not None and callable(getattr(worker, "resume", None)):
                worker.resume()
            self._update_download_task(task_id, state="downloading")
        else:
            if control is not None:
                control.pause()
            elif worker is not None and callable(getattr(worker, "pause", None)):
                worker.pause()
            else:
                self._notify("Пауза не поддерживается", "Эту операцию нельзя приостановить на текущем этапе.", "warning")
                return
            self._update_download_task(task_id, state="paused")

    def resume_download_task(self, task_id: str) -> None:
        task = self._download_tasks.get(str(task_id))
        if not task or task.get("state") != "paused":
            return
        control = task.get("control")
        worker = task.get("worker")
        if control is not None:
            control.resume()
        elif worker is not None and callable(getattr(worker, "resume", None)):
            worker.resume()
        self._update_download_task(task_id, state="downloading")

    def cancel_download_task(self, task_id: str) -> None:
        task = self._download_tasks.get(str(task_id))
        if task is None:
            return
        if task.get("state") in {"completed", "failed", "cancelled"}:
            self.remove_download_task(task_id)
            return
        callback = task.get("cancel_callback")
        if callable(callback):
            callback(str(task_id))
            return
        worker = task.get("worker")
        if worker is not None and callable(getattr(worker, "cancel", None)):
            worker.cancel()
            self._update_download_task(task_id, state="cancelling", details="Останавливаем загрузку…")

    def remove_download_task(self, task_id: str) -> None:
        task = self._download_tasks.get(str(task_id))
        if task is None:
            return
        if task.get("state") in {"queued", "downloading", "paused", "cancelling"}:
            self.cancel_download_task(task_id)
            return
        self._download_tasks.pop(str(task_id), None)
        self._download_task_workers.pop(str(task_id), None)
        self._schedule_activity_refresh()

    def _notify(self, title: str, message: str, kind: str = "info", duration: int = 4500):
        kind = kind if kind in {"info", "success", "warning", "error"} else "info"
        log_method = logging.error if kind == "error" else (logging.warning if kind == "warning" else logging.info)
        log_method("%s: %s", title, message.replace("\n", " | "))
        record = {
            "id": uuid.uuid4().hex,
            "time": time.time(),
            "time_label": time.strftime("%d.%m.%Y %H:%M", time.localtime()),
            "title": str(title)[:100], "message": str(message)[:1000],
            "kind": kind, "read": False,
        }
        self._notifications.append(record)
        self._notifications = self._notifications[-100:]
        self._persist_notifications()
        self._refresh_notifications()
        if hasattr(self, "toast") and self._notification_filters.get(kind, True):
            self.toast.show_message(title, message, kind, duration)

    # -------------------------- Navigation / theme --------------------------
    def navigate(self, index: int, remember: bool = True):
        if index < 0 or index >= self.stack.count():
            return
        current = self.stack.currentIndex()
        if current == getattr(self, "settings_page_index", 3) and index != current and self._settings_dirty:
            self._notify(
                "Настройки ещё не сохранены",
                "Сначала нажми «Сохранить все настройки». Пока изменения не сохранены, выйти из этого раздела нельзя.",
                "warning", 6500,
            )
            return
        if current != index and remember and hasattr(self, "_navigation_history"):
            self._navigation_history.append(current)
            self._navigation_history = self._navigation_history[-40:]
            self._forward_history.clear()
        # Переключаем страницы без opacity/compositing-анимации. На слабых
        # интегрированных GPU QGraphicsOpacityEffect создаёт off-screen буфер
        # всей страницы и заметно снижает FPS при переходах между каталогами.
        self.stack.setCurrentIndex(index)
        for i, button in enumerate(self.nav_buttons):
            button.setProperty("active", i == index)
            button.style().unpolish(button)
            button.style().polish(button)
        if index == 1:
            self._refresh_mod_list()
            if hasattr(self, "profile_workspace") and self.profile_workspace.currentIndex() == 0:
                self.search_mods()
        elif index == 4:
            self._refresh_logs()

    # -------------------------- Keyboard and mouse navigation --------------------------
    def _hotkeys_master_changed(self, enabled: bool) -> None:
        self.advanced_hotkeys_check.setEnabled(bool(enabled))
        for editor in self.hotkey_edits.values():
            editor.setEnabled(bool(enabled and self.advanced_hotkeys_check.isChecked()))
        self._configure_hotkeys()
        self._settings_changed()

    def _hotkeys_advanced_changed(self, enabled: bool) -> None:
        master = self.hotkeys_enabled_check.isChecked()
        for editor in self.hotkey_edits.values():
            editor.setEnabled(bool(master and enabled))
        self._configure_hotkeys()
        self._settings_changed()

    def _hotkey_key_changed(self, *_args) -> None:
        self._configure_hotkeys()
        self._settings_changed()

    def _configure_hotkeys(self) -> None:
        enabled = bool(getattr(self, "hotkeys_enabled_check", None) and self.hotkeys_enabled_check.isChecked())
        app = QApplication.instance()
        if app is not None:
            if enabled and not self._hotkey_filter_installed:
                app.installEventFilter(self)
                self._hotkey_filter_installed = True
            elif not enabled and self._hotkey_filter_installed:
                app.removeEventFilter(self)
                self._hotkey_filter_installed = False
        for shortcut in self._hotkey_shortcuts:
            shortcut.setEnabled(False)
            shortcut.deleteLater()
        self._hotkey_shortcuts.clear()
        if not enabled or not self.advanced_hotkeys_check.isChecked():
            return
        focused = QApplication.focusWidget()
        if focused is not None and any(
                focused is editor or editor.isAncestorOf(focused)
                for editor in self.hotkey_edits.values()):
            return
        actions = {
            "page_game": lambda: self.navigate(0),
            "page_mods": lambda: self.navigate(1),
            "page_city": lambda: self.navigate(2),
            "page_settings": lambda: self.navigate(3),
            "page_updates": lambda: self.navigate(4),
            "launch": self.launch_selected,
            "downloads": self.toggle_downloads,
            "notifications": self.toggle_notifications,
            "search": self._focus_mod_search,
            "back": self._hotkey_go_back,
            "forward": self._hotkey_go_forward,
        }
        for key, callback in actions.items():
            editor = self.hotkey_edits.get(key)
            sequence = editor.keySequence() if editor is not None else QKeySequence()
            if sequence.isEmpty():
                continue
            shortcut = QShortcut(sequence, self)
            shortcut.setContext(Qt.ApplicationShortcut)
            shortcut.activated.connect(callback)
            self._hotkey_shortcuts.append(shortcut)

    def _focus_mod_search(self) -> None:
        self.navigate(1)
        if hasattr(self, "profile_workspace"):
            self._switch_profile_workspace(0, search=False)
        if hasattr(self, "mod_search_edit"):
            self.mod_search_edit.setFocus(Qt.ShortcutFocusReason)
            self.mod_search_edit.selectAll()

    def _hotkey_go_back(self) -> None:
        if hasattr(self, "activity_drawer") and self.activity_drawer.isVisible():
            self.activity_drawer.hide()
            return
        page = getattr(self, "modrinth_details_page", None)
        if page is not None and page.close_preview():
            return
        if page is not None and page.isVisible():
            self._close_modrinth_details()
            return
        if self._navigation_history:
            previous = self._navigation_history[-1]
            current = self.stack.currentIndex()
            # Do not discard a history entry when the settings dirty guard blocks navigation.
            self.navigate(previous, remember=False)
            if self.stack.currentIndex() == previous and previous != current:
                self._navigation_history.pop()
                self._forward_history.append(current)

    def _hotkey_go_forward(self) -> None:
        if hasattr(self, "activity_drawer") and self.activity_drawer.isVisible():
            self.activity_drawer.hide()
        if self._forward_history:
            target = self._forward_history[-1]
            current = self.stack.currentIndex()
            if target != current:
                self.navigate(target, remember=False)
                if self.stack.currentIndex() == target:
                    self._forward_history.pop()
                    self._navigation_history.append(current)

    def eventFilter(self, watched, event):
        if isinstance(watched, QKeySequenceEdit) and event.type() == QEvent.FocusOut:
            QTimer.singleShot(0, self._configure_hotkeys)
        active_window = QApplication.activeWindow()
        belongs_to_launcher = active_window is self
        if isinstance(active_window, QWidget) and active_window is not self:
            try:
                belongs_to_launcher = self.isAncestorOf(active_window)
            except RuntimeError:
                belongs_to_launcher = False
        if self.isVisible() and belongs_to_launcher and self.hotkeys_enabled_check.isChecked():
            if event.type() == QEvent.MouseButtonPress:
                button = event.button()
                if button in (Qt.XButton1, Qt.XButton2) and active_window is not self:
                    if button == Qt.XButton1 and callable(getattr(active_window, "reject", None)):
                        active_window.reject()
                    elif callable(getattr(active_window, "close", None)):
                        active_window.close()
                    return True
                if button == Qt.XButton1:
                    self._hotkey_go_back()
                    return True
                if button == Qt.XButton2:
                    self._hotkey_go_forward()
                    return True
            elif event.type() == QEvent.KeyPress and event.key() == Qt.Key_Escape:
                if event.modifiers() == Qt.NoModifier:
                    if active_window is not self:
                        reject = getattr(active_window, "reject", None)
                        if callable(reject):
                            reject()
                            return True
                    page = getattr(self, "modrinth_details_page", None)
                    if hasattr(self, "activity_drawer") and self.activity_drawer.isVisible():
                        self.activity_drawer.hide()
                        return True
                    if page is not None and page.close_preview():
                        return True
                    if page is not None and page.isVisible():
                        self._close_modrinth_details()
                        return True
        return super().eventFilter(watched, event)

    def apply_theme(self):
        try:
            data = {
                "mode": str(self.theme_combo.currentData() or "custom") if hasattr(self, "theme_combo") else "dark",
                "palette": dict(self.appearance_palette),
                "geometry": dict(self.appearance_geometry),
            }
            # В узком окне плотность автоматически уменьшается, но не ниже
            # читаемого порога. Сохранённая пользователем плотность не меняется.
            effective_geometry = dict(self.appearance_geometry)
            width = max(1, self.width())
            configured_density = int(effective_geometry.get("density", 100))
            responsive_density = 100 if width >= 1240 else (92 if width >= 1020 else (86 if width >= 850 else 80))
            effective_geometry["density"] = min(configured_density, responsive_density)
            data["geometry"] = effective_geometry
            self.setStyleSheet(self.appearance_manager.stylesheet(data))
            self._effective_density = effective_geometry["density"]
            if hasattr(self, "sidebar"):
                configured_sidebar = int(self.appearance_geometry.get("sidebar_width", 216))
                responsive_sidebar = min(configured_sidebar, max(164, min(216, round(width * 0.205))))
                self.sidebar.setFixedWidth(responsive_sidebar)
            if hasattr(self, "content_layout"):
                margin = 10 if width < 900 else (13 if width < 1100 else 18)
                self.content_layout.setContentsMargins(margin, 12, margin, 9)
            if hasattr(self, "title_bar"):
                self.title_bar.setFixedHeight(int(self.appearance_geometry.get("titlebar_height", 66)))
            self._update_card_shadows()
            self._refresh_appearance_color_buttons()
            self._refresh_background_image_preview()
            if hasattr(self, "toast") and self.toast.isVisible():
                self.toast.reposition()
        except Exception:
            log.exception("Не удалось применить пользовательскую тему")

    def _update_card_shadows(self):
        enabled = bool(self.appearance_geometry.get("shadows", False))
        strength = int(self.appearance_geometry.get("shadow_strength", 20))
        enabled = enabled and strength > 0 and not bool(self.appearance_geometry.get("low_effects", True))
        root = getattr(self, "window_root", None)
        if root is not None:
            effect = root.graphicsEffect()
            if enabled:
                if not isinstance(effect, QGraphicsDropShadowEffect):
                    effect = QGraphicsDropShadowEffect(root)
                    root.setGraphicsEffect(effect)
                effect.setBlurRadius(8 + strength * 0.24)
                effect.setOffset(0, 2 + strength * 0.055)
                effect.setColor(QColor(0, 0, 0, int(strength * 1.5)))
            elif isinstance(effect, QGraphicsDropShadowEffect):
                root.setGraphicsEffect(None)
        for frame in self.findChildren(QFrame):
            if frame.objectName() not in ("Card", "HeroCard"):
                continue
            effect = frame.graphicsEffect()
            if enabled:
                if not isinstance(effect, QGraphicsDropShadowEffect):
                    effect = QGraphicsDropShadowEffect(frame)
                    frame.setGraphicsEffect(effect)
                is_hero = frame.objectName() == "HeroCard"
                effect.setBlurRadius((10 if is_hero else 6) + strength * (0.25 if is_hero else 0.19))
                effect.setOffset(0, (2 if is_hero else 1) + strength * (0.055 if is_hero else 0.04))
                effect.setColor(QColor(0, 0, 0, int(strength * (1.2 if is_hero else 0.75))))
            elif isinstance(effect, QGraphicsDropShadowEffect):
                frame.setGraphicsEffect(None)

    def toggle_maximized(self):
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    def _set_status(self, text: str):
        self.title_bar.status.setText("●  " + text.upper())

    # -------------------------- Startup --------------------------
    def _startup(self):
        self.load_versions()
        QTimer.singleShot(450, self.load_static_content)

    def _retain_worker(self, worker):
        if worker not in self.workers:
            self.workers.append(worker)
        worker.finished.connect(lambda current=worker: self.workers.remove(current)
        if current in self.workers else None)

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
        if self.launch_worker and self.launch_worker.isRunning():
            return
        ram = self.ram_slider.value() if hasattr(self, "ram_slider") else int(self.settings.value("game/ram", 4))
        java_path = self.java_edit.text().strip() if hasattr(self, "java_edit") else str(
            self.settings.value("game/java_path", ""))
        auto_java = self.auto_java_check.isChecked() if hasattr(self, "auto_java_check") else self.settings.value(
            "game/auto_java", True, type=bool)
        jvm_arguments = self.jvm_edit.text().strip() if hasattr(self, "jvm_edit") else str(
            self.settings.value("game/jvm_arguments", ""))
        button.setEnabled(False)
        self._launch_button_in_use = button
        self._set_status("запуск Minecraft")
        self.launch_worker = LaunchWorker(
            str(game_root), str(instance_dir), str(version_id), account, ram,
            java_path, auto_java, jvm_arguments,
        )
        self.launch_worker.progress.connect(self._set_status)
        self.launch_worker.started_game.connect(self._game_started)
        self.launch_worker.failed.connect(self._launch_failed)
        self.launch_worker.start()

    def _game_started(self, message: str):
        if self._launch_button_in_use is not None:
            self._launch_button_in_use.setEnabled(not (self.maintenance_mode or self.minimum_version_block))
        self._launch_button_in_use = None
        self._set_status("Minecraft запущен")
        self.install_status.setText(message)
        log.info(message)

    def _launch_failed(self, message: str):
        if self._launch_button_in_use is not None:
            self._launch_button_in_use.setEnabled(not (self.maintenance_mode or self.minimum_version_block))
        self._launch_button_in_use = None
        self._game_process_pid = 0
        self._set_status("ошибка запуска")
        self._notify("Не удалось запустить Minecraft", message, "error", 8000)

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

    def open_discord_games_settings(self) -> None:
        """Open Discord's built-in registered-games/activity settings."""
        discord_settings = QUrl("discord://-/settings/game-activity")
        if not QDesktopServices.openUrl(discord_settings):
            self._notify(
                "Открой игровую активность Discord",
                "В Discord открой Настройки пользователя → Зарегистрированные игры. "
                "Включи отображение текущей активности и один раз добавь FiercyLauncher.exe. "
                "Application ID и Rich Presence для этого способа не нужны.",
                "info", 8500,
            )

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
                installed = bool(profile.get("installed_version_id"))
                item = QListWidgetItem()
                item.setData(Qt.UserRole, profile_id)
                item.setData(Qt.UserRole + 1, " ".join((
                    str(profile.get("name", "")), version, loader,
                    str(profile.get("instance_folder") or profile_id),
                )).casefold())
                item.setSizeHint(QSize(520, 72))
                profile_list.addItem(item)
                row = QWidget(profile_list)
                row.setObjectName("MyProfileRow")
                row.setAttribute(Qt.WA_TransparentForMouseEvents, True)
                row_layout = QHBoxLayout(row)
                row_layout.setContentsMargins(12, 8, 12, 8)
                row_layout.setSpacing(10)
                glyph = QLabel("FZ" if profile.get("kind") == PACK_ID else "MC")
                glyph.setObjectName("MyProfileGlyph")
                glyph.setAlignment(Qt.AlignCenter)
                glyph.setFixedSize(40, 40)
                row_layout.addWidget(glyph)
                text_column = QVBoxLayout()
                text_column.setContentsMargins(0, 0, 0, 0)
                text_column.setSpacing(2)
                name_label = QLabel(str(profile.get("name", "Без названия")))
                name_label.setObjectName("MyProfileName")
                meta_label = QLabel(f"{version}  ·  {loader}  ·  Папка: instances/{profile.get('instance_folder') or profile_id}")
                meta_label.setObjectName("Muted")
                meta_label.setWordWrap(True)
                text_column.addWidget(name_label)
                text_column.addWidget(meta_label)
                row_layout.addLayout(text_column, 1)
                state_label = QLabel("УСТАНОВЛЕНА" if installed else "НЕ УСТАНОВЛЕНА")
                state_label.setObjectName("MyProfileInstalled" if installed else "MyProfilePending")
                row_layout.addWidget(state_label, 0, Qt.AlignVCenter)
                profile_list.setItemWidget(item, row)
                if profile_id == self.active_profile_id:
                    profile_list.setCurrentItem(item)
            if not profiles:
                empty_item = QListWidgetItem("Пока нет сборок. Нажми «Создать сборку», чтобы начать.")
                empty_item.setFlags(Qt.NoItemFlags)
                empty_item.setSizeHint(QSize(520, 62))
                profile_list.addItem(empty_item)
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
                self.profile_folder_label.setText(
                    f"Папка сборки: {self._instance_dir()}\nОбщие версии и библиотеки: {self._profile_game_root()}")
            else:
                self.profile_folder_label.setText("Профили необязательны. Создай сборку только тогда, когда нужны отдельные моды и настройки.")
        if hasattr(self, "profile_summary_label"):
            if has_profile:
                self.profile_summary_label.setText(
                    f"Сборка: {profile.get('name', 'Без названия')}  ·  "
                    f"Minecraft: {profile.get('minecraft_version') or 'не выбрана'}  ·  "
                    f"Загрузчик: {str(profile.get('loader', 'vanilla')).title()}"
                )
            else:
                self.profile_summary_label.setText("Пока нет пользовательских сборок")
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
        from minecraft_service import LoaderVersionListWorker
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

    # -------------------------- Mods and imports --------------------------
    def _filter_profile_mod_list(self, *_args):
        if not hasattr(self, "profile_mod_list"):
            return
        query = self.profile_mod_search_edit.text().strip().casefold() if hasattr(self, "profile_mod_search_edit") else ""
        mode = str(self.profile_mod_filter_combo.currentData() or "all") if hasattr(self, "profile_mod_filter_combo") else "all"
        visible = 0
        total = self.profile_mod_list.count()
        for index in range(total):
            item = self.profile_mod_list.item(index)
            data = item.data(Qt.UserRole) or {}
            name = str(data.get("name", ""))
            enabled = bool(data.get("enabled", False))
            match_query = not query or query in name.casefold()
            match_mode = mode == "all" or (mode == "enabled" and enabled) or (mode == "disabled" and not enabled)
            show = match_query and match_mode
            item.setHidden(not show)
            if show:
                visible += 1
        if hasattr(self, "mod_count_label"):
            suffix = f" · отображается: {visible}/{total}" if query or mode != "all" else ""
            base_text = str(self.mod_count_label.property("baseText") or self.mod_count_label.text())
            self.mod_count_label.setText(base_text + suffix)

    def _refresh_mod_list(self):
        if not hasattr(self, "profile_mod_list"):
            return
        self.profile_mod_list.clear()
        if not self._has_active_profile():
            self.mod_count_label.setText("Создай или выбери сборку, чтобы управлять её содержимым.")
            return
        try:
            mods = list_mod_files(self._instance_dir())
        except Exception as exc:
            self.mod_count_label.setText(f"Не удалось прочитать папку mods: {exc}")
            return

        metadata = {}
        metadata_path = self._instance_dir() / ".fiercy" / "modrinth-installed.json"
        try:
            if metadata_path.is_file():
                loaded = json.loads(metadata_path.read_text(encoding="utf-8"))
                metadata = loaded if isinstance(loaded, dict) else {}
        except Exception:
            log.exception("Не удалось прочитать привязки установленных модов Modrinth")

        for mod in mods:
            item = QListWidgetItem()
            item.setData(Qt.UserRole, mod)
            item.setSizeHint(__import__("PyQt5.QtCore", fromlist=["QSize"]).QSize(420, 58))
            self.profile_mod_list.addItem(item)
            row = QWidget(self.profile_mod_list)
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(8, 3, 8, 3)
            row_layout.setSpacing(10)
            enabled = QCheckBox()
            enabled.setChecked(bool(mod.get("enabled")))
            enabled.setToolTip("Включить мод" if not mod.get("enabled") else "Отключить мод")
            enabled.stateChanged.connect(
                lambda state, filename=mod["name"]: self._set_mod_enabled_from_checkbox(filename, state == Qt.Checked)
            )
            row_layout.addWidget(enabled)

            icon_label = QLabel()
            icon_label.setFixedSize(38, 38)
            icon_label.setAlignment(Qt.AlignCenter)
            icon_label.setObjectName("InstalledModIcon")
            icon_cache = getattr(self, "_installed_mod_icon_cache", None)
            if icon_cache is None:
                self._installed_mod_icon_cache = {}
                icon_cache = self._installed_mod_icon_cache
            cache_key = (mod.get("path", ""), int(mod.get("size", 0)))
            if cache_key not in icon_cache:
                icon_cache[cache_key] = self._read_mod_icon(mod.get("path", ""))
            icon_pixmap = icon_cache.get(cache_key)
            if icon_pixmap is not None:
                icon_label.setPixmap(icon_pixmap.scaled(36, 36, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            else:
                icon_label.setText("MOD")
            row_layout.addWidget(icon_label)

            title = QPushButton(str(mod["name"]))
            title.setObjectName("InstalledModTitle")
            title.setFlat(True)
            title.setMinimumHeight(40)
            title.setCursor(Qt.PointingHandCursor)
            title.setToolTip("Нажми, чтобы открыть страницу мода Modrinth, если он был установлен из каталога")
            title.setStyleSheet("")
            title.setContextMenuPolicy(Qt.CustomContextMenu)
            title.customContextMenuRequested.connect(lambda pos, filename=str(mod["name"]), widget=title:
                self._show_installed_mod_menu(filename, widget.mapToGlobal(pos)))
            row.setContextMenuPolicy(Qt.CustomContextMenu)
            row.customContextMenuRequested.connect(lambda pos, filename=str(mod["name"]), widget=row:
                self._show_installed_mod_menu(filename, widget.mapToGlobal(pos)))
            row_layout.addWidget(title, 1)
            size_mb = float(mod.get("size", 0)) / (1024 * 1024)
            state_label = QLabel(f"{size_mb:.1f} МБ")
            state_label.setObjectName("Muted")
            row_layout.addWidget(state_label)
            project_info = metadata.get(mod["name"], {})
            if isinstance(project_info, dict) and project_info.get("project_id"):
                title.clicked.connect(
                    lambda _checked=False, info=dict(project_info): self.open_modrinth_project_details(info)
                )
            else:
                title.clicked.connect(
                    lambda _checked=False, name=str(mod["name"]): self._search_installed_mod(name)
                )
            self.profile_mod_list.setItemWidget(item, row)

        enabled_count = sum(1 for item in mods if item["enabled"])
        disabled_count = len(mods) - enabled_count
        instance = self._instance_dir()
        resource_count = len(list((instance / "resourcepacks").glob("*"))) if (instance / "resourcepacks").exists() else 0
        shader_count = len(list((instance / "shaderpacks").glob("*"))) if (instance / "shaderpacks").exists() else 0
        map_count = len([path for path in (instance / "saves").iterdir() if path.is_dir()]) if (instance / "saves").exists() else 0
        summary = (
            f"Моды: {len(mods)} · включено: {enabled_count} · отключено: {disabled_count}  ·  "
            f"Ресурспаки: {resource_count}  ·  Шейдеры: {shader_count}  ·  Карты: {map_count}"
        )
        self.mod_count_label.setProperty("baseText", summary)
        self.mod_count_label.setText(summary)
        self._filter_profile_mod_list()

    @staticmethod
    def _read_mod_icon(path: str):
        """Read a conventional small icon from a mod JAR without loading its classes."""
        try:
            import zipfile
            from PyQt5.QtGui import QPixmap
            with zipfile.ZipFile(path, "r") as archive:
                names = archive.namelist()
                candidates = ["icon.png", "logo.png", "assets/icon.png", "META-INF/icon.png",
                              "icon.jpg", "logo.jpg", "icon.webp"]
                # Respect metadata-supported icon paths (Fabric icon / Forge logoFile).
                if "fabric.mod.json" in names:
                    try:
                        manifest = json.loads(archive.read("fabric.mod.json").decode("utf-8"))
                        icon_entry = manifest.get("icon", "")
                        if isinstance(icon_entry, dict):
                            icon_entry = next(iter(icon_entry.values()), "")
                        if isinstance(icon_entry, str) and icon_entry.strip():
                            candidates.insert(0, icon_entry.strip().lstrip("/"))
                    except Exception:
                        pass
                for metadata_name in ("META-INF/mods.toml", "META-INF/neoforge.mods.toml"):
                    if metadata_name in names:
                        try:
                            metadata_text = archive.read(metadata_name).decode("utf-8", errors="ignore")
                            logo_match = re.search(r'(?im)^\s*logoFile\s*=\s*["\']([^"\']+)["\']', metadata_text)
                            if logo_match:
                                candidates.insert(0, logo_match.group(1).strip().lstrip("/"))
                        except Exception:
                            pass
                selected = next((name for name in candidates if name in names), None)
                if not selected:
                    selected = next((name for name in names if name.lower().endswith(("/icon.png", "/logo.png"))), None)
                if not selected:
                    return None
                info = archive.getinfo(selected)
                if info.file_size > 1024 * 1024:
                    return None
                payload = archive.read(selected)
            pixmap = QPixmap()
            return pixmap if pixmap.loadFromData(payload) else None
        except Exception:
            return None

    def _set_mod_enabled_from_checkbox(self, filename: str, enabled: bool):
        if not self._has_active_profile():
            return
        try:
            set_mod_enabled(self._instance_dir(), filename, enabled)
            self._refresh_mod_list()
        except Exception as exc:
            self._notify("Не удалось изменить состояние мода", str(exc), "error")
            self._refresh_mod_list()

    def _show_mod_context_menu(self, position):
        item = self.profile_mod_list.itemAt(position)
        if item is None:
            return
        self.profile_mod_list.setCurrentItem(item)
        menu = QMenu(self)
        remove_action = menu.addAction("Удалить мод")
        remove_action.triggered.connect(self.remove_selected_mod)
        menu.exec_(self.profile_mod_list.viewport().mapToGlobal(position))

    def _search_installed_mod(self, name: str):
        self.profile_tabs.setCurrentIndex(1)
        self.mod_content_type_combo.setCurrentIndex(self.mod_content_type_combo.findData("mod"))
        self.mod_search_edit.setText(Path(name).stem)
        self.search_mods()

    def _toggle_mod_item(self, item):
        if item:
            self.profile_mod_list.setCurrentItem(item)
            self.toggle_selected_mod()

    def toggle_selected_mod(self):
        if not self._has_active_profile():
            self._notify("Сборка не выбрана", "Сначала создай профиль.", "info")
            return
        item = self.profile_mod_list.currentItem()
        if item is None:
            self._notify("Мод не выбран", "Выбери мод из списка.", "info")
            return
        info = item.data(Qt.UserRole) or {}
        try:
            new_path = set_mod_enabled(self._instance_dir(), info.get("name", ""), not bool(info.get("enabled")))
            self._notify("Состояние мода изменено", f"Файл: {new_path.name}", "success")
            self._refresh_mod_list()
        except Exception as exc:
            self._notify("Не удалось изменить мод", str(exc), "error")

    def _show_installed_mod_menu(self, filename: str, global_pos):
        menu = QMenu(self)
        remove = menu.addAction("Удалить мод")
        if menu.exec_(global_pos) is remove:
            folder = (self._instance_dir() / "mods").resolve()
            candidate = (folder / Path(filename).name).resolve()
            try:
                if candidate.parent != folder or not candidate.is_file():
                    raise ValueError("Файл больше не находится в папке mods этой сборки.")
                candidate.unlink()
                self._refresh_mod_list()
                self._notify("Мод удалён", candidate.name, "success")
            except Exception as exc:
                self._notify("Не удалось удалить мод", str(exc), "error")

    def remove_selected_mod(self):
        if not self._has_active_profile():
            return
        item = self.profile_mod_list.currentItem()
        if item is None:
            self._notify("Мод не выбран", "Сначала выбери мод.", "info")
            return
        info = item.data(Qt.UserRole) or {}
        path = Path(info.get("path", ""))
        try:
            if path.parent.resolve() != (self._instance_dir() / "mods").resolve() or not path.is_file():
                raise ValueError("Выбранный файл больше не находится в папке mods этой сборки.")
            path.unlink()
            self._notify("Мод удалён", path.name, "success")
            self._refresh_mod_list()
        except Exception as exc:
            self._notify("Не удалось удалить мод", str(exc), "error")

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
            self.catalog_target_hint.setText(
                f"Новые моды и дополнения будут установлены в сборку «{profile.get('name', 'Без названия')}» "
                f"({profile.get('minecraft_version', '?')} · {profile.get('loader', 'vanilla')})."
            )
        else:
            self.catalog_target_hint.setText("Сначала выбери сборку. Готовые Modrinth-сборки можно скачать отдельно.")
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
            modpack_marker = instance / ".fiercy" / "modrinth-modpack.json"
            if modpack_marker.is_file():
                try:
                    marker_data = json.loads(modpack_marker.read_text(encoding="utf-8"))
                    if isinstance(marker_data, dict) and marker_data.get("project_id") and profile.get("installed_version_id"):
                        installed.add(str(marker_data["project_id"]))
                except (OSError, ValueError, UnicodeError):
                    log.warning("Не удалось прочитать запись Modrinth-сборки: %s", modpack_marker)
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

        query = self.mod_search_edit.text().strip()
        sort = str(self.mod_sort_combo.currentData() or "downloads")
        filter_key = (query.casefold(), project_type, sort, game_version, loader)
        if load_more and filter_key != self._mod_search_filter_key:
            load_more = False
        if not load_more:
            self._mod_image_queue.clear()
            self._mod_search_offset = 0
            self._mod_search_total = 0
            self._mod_search_filter_key = filter_key
            self.mod_catalog_widget.clear("Загружаем популярные проекты Modrinth…")
        elif self._mod_search_offset >= self._mod_search_total > 0:
            return

        offset = self._mod_search_offset if load_more else 0
        self.mod_catalog_widget.set_loading(True, "Загружаем ещё проекты…" if load_more else
                                            "Загружаем популярные проекты Modrinth…")
        compatibility_label = f"Minecraft {game_version}"
        if project_type == "mod" and loader and loader != "vanilla":
            compatibility_label += f" · совместимость загрузчика проверяется в версиях проекта ({loader})"
        self.mod_status_label.setText(f"{project_type.capitalize()} · {compatibility_label}")
        worker = ModrinthSearchWorker(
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
        current_key = (
            self.mod_search_edit.text().strip().casefold(),
            str(self.mod_content_type_combo.currentData() or "modpack"),
            str(self.mod_sort_combo.currentData() or "downloads"),
            *(self._catalog_mod_compatibility() if self._has_catalog_target_profile() else ("", "")),
        )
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
        self._notify("Операция Modrinth не выполнена", message, "error", 7500)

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
            self._notify("Modrinth не вернул ID проекта", "Не удалось определить проект для установки.", "error")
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
            worker = ModrinthInstallWorker(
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
            self._notify("Не удалось установить мод", message, "error", 7500)
        else:
            paths = list(task.get("paths") or [])
            if not paths:
                self._update_download_task(task_id, state="failed", details="Modrinth не вернул файлы.", speed_label="")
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
                created = self.profile_manager.create(
                    name, description=f"Сборка Modrinth: {metadata.get('name', name)}", kind="modpack",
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
                marker = instance_meta / "modrinth-modpack.json"
                temp_marker = marker.with_suffix(".tmp")
                temp_marker.write_text(json.dumps({
                    "schema": 1, "project_id": project_id,
                    "name": str(metadata.get("name") or archive.stem),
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
            self.settings.value("game/auto_java", True, type=bool), "", self,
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

    # -------------------------- GitHub updates and content --------------------------
    def check_updates(self, silent: bool = False):
        if self.release_worker and self.release_worker.isRunning():
            return
        self.check_updates_button.setEnabled(False)
        self.update_status.setText("Проверяем последний GitHub Release…")
        self._set_status("проверка обновлений")
        self.release_worker = ReleaseCheckWorker(GITHUB_API_LATEST, self)
        self.release_worker.checked.connect(lambda data, quiet=silent: self._release_checked(data, quiet))
        self.release_worker.failed.connect(self._release_failed)
        self.release_worker.start()

    def _release_checked(self, data: dict, silent: bool):
        self.check_updates_button.setEnabled(True)
        self._latest_release_version = str(data.get("latest_version", "") or "")
        self._refresh_minimum_version_gate(self._latest_release_version)
        if not data.get("has_release"):
            self.update_status.setText("На GitHub ещё не опубликован ни один релиз.")
            self._set_status("релизов пока нет")
            return
        if not data.get("update_available"):
            self.update_status.setText(
                f"Установлена актуальная версия {LAUNCHER_VERSION}. Последняя: {data.get('latest_version', LAUNCHER_VERSION)}.")
            self._set_status("лаунчер обновлён")
            if not silent:
                self._notify("Обновления", "Установлена последняя версия FiercyLauncher.", "success")
            return
        latest = data.get("latest_version", "")
        self.update_status.setText(f"Доступна версия {latest}. Текущая: {LAUNCHER_VERSION}.")
        self._set_status(f"доступно обновление {latest}")
        if silent:
            auto_install = self.settings.value("updates/auto_install", True, type=bool)
            if auto_install:
                self._notify(
                    "Обновление FiercyLauncher найдено",
                    f"Версия {latest} будет загружена и установлена автоматически. SHA-256 проверяется перед заменой файлов.",
                    "info", 8000,
                )
                self._start_update_download(data)
            else:
                self._notify("Доступно обновление FiercyLauncher",
                             f"Версия {latest} доступна в GitHub Releases. Открой раздел «Обновления и логи» и нажми «Проверить GitHub Releases», чтобы скачать её.",
                             "info", 8000)
            return
        self._notify("Начинается обновление",
                     f"Скачиваем FiercyLauncher {latest}. После проверки SHA-256 приложение перезапустится.", "info",
                     6000)
        self._start_update_download(data)

    def _release_failed(self, message: str):
        self.check_updates_button.setEnabled(True)
        self.update_status.setText("Не удалось проверить GitHub Releases. Лаунчер продолжит работать без обновления.")
        self._set_status("ошибка проверки GitHub")
        log.warning("GitHub update check: %s", message)

    def _start_update_download(self, data: dict):
        self._update_sha256 = str(data.get("sha256", "")).lower().strip()
        update_control = DownloadTaskControl()
        self._update_task_id = "launcher-update-" + uuid.uuid4().hex
        self.download_worker = AssetDownloadWorker(
            data["download_url"], data["sha256"], data["asset_name"], self,
            download_control=update_control, rate_limiter=self.download_rate_limiter,
        )
        self._register_download_task(
            self._update_task_id, f"Обновление FiercyLauncher {data.get('latest_version', '')}",
            str(data.get("asset_name", "Архив обновления")), control=update_control,
            worker=self.download_worker, state="downloading",
        )
        self.download_worker.progress.connect(self._update_download_progress)
        self.download_worker.completed.connect(self._update_downloaded)
        self.download_worker.failed.connect(self._update_download_failed)
        self.download_worker.cancelled.connect(self._update_cancelled)
        self.update_progress.show()
        self.update_progress.setValue(0)
        self.cancel_download_button.show()
        self.check_updates_button.setEnabled(False)
        self.update_status.setText(f"Загрузка FiercyLauncher {data.get('latest_version')}…")
        self.download_worker.start()

    def _update_download_progress(self, percent: int, total: int, speed: float, status: str):
        if percent >= 0:
            self.update_progress.setValue(percent)
        speed_mbps = speed / 1048576
        if percent >= 0 and total > 0:
            downloaded = total * percent / 100
            details = f"{percent}% · {downloaded / 1048576:.1f}/{total / 1048576:.1f} МБ"
        else:
            details = "Размер пока неизвестен"
        self.update_status.setText(f"{status} · {details} · {speed_mbps:.2f} МБ/с")
        if getattr(self, "_update_task_id", ""):
            current_state = self._download_tasks.get(self._update_task_id, {}).get("state", "downloading")
            next_state = current_state if current_state in {"paused", "cancelling"} else "downloading"
            self._update_download_task(self._update_task_id, state=next_state,
                                       progress=percent, details=f"{details} · {speed_mbps:.2f} МБ/с",
                                       speed_label=f"{speed_mbps:.2f} МБ/с")
        self._set_status("загрузка обновления")

    def cancel_update_download(self):
        if self.download_worker and self.download_worker.isRunning():
            self.download_worker.cancel()
            if getattr(self, "_update_task_id", ""):
                self._update_download_task(self._update_task_id, state="cancelling", details="Останавливаем загрузку…")
            self.cancel_download_button.setEnabled(False)
            self.update_status.setText("Отменяем загрузку…")

    def _update_cancelled(self):
        if getattr(self, "_update_task_id", ""):
            self._update_download_task(self._update_task_id, state="cancelled", details="Загрузка обновления отменена.", speed_label="")
        self.cancel_download_button.hide()
        self.cancel_download_button.setEnabled(True)
        self.check_updates_button.setEnabled(True)
        self.update_status.setText("Загрузка обновления отменена.")
        self._set_status("обновление отменено")

    def _update_downloaded(self, archive_path: str):
        if getattr(self, "_update_task_id", ""):
            self._update_download_task(self._update_task_id, state="completed", progress=100,
                                       details="Архив загружен и SHA-256 проверен.", speed_label="")
        self._update_archive = archive_path
        self.cancel_download_button.hide()
        self.update_progress.setValue(100)
        self.update_status.setText("Архив загружен и SHA-256 проверен. Готовим безопасную замену файлов…")
        QTimer.singleShot(800, self._apply_update)

    def _update_download_failed(self, message: str):
        if getattr(self, "_update_task_id", ""):
            self._update_download_task(self._update_task_id, state="failed", details=str(message)[:260], speed_label="")
        self.cancel_download_button.hide()
        self.cancel_download_button.setEnabled(True)
        self.check_updates_button.setEnabled(True)
        self.update_status.setText("Не удалось скачать обновление. Текущая версия не изменена.")
        self._set_status("ошибка загрузки обновления")
        self._notify("Ошибка обновления", message, "error", 7500)

    def _apply_update(self):
        if not self._update_archive:
            return
        workers = list(self.workers) + [self.version_worker, self.install_worker, self.launch_worker,
                                        self.release_worker, self.download_worker, self.content_worker,
                                        self.banner_worker]
        if any(worker is not None and worker.isRunning() for worker in workers):
            QTimer.singleShot(500, self._apply_update)
            return
        frozen = bool(getattr(sys, "frozen", False))
        if frozen:
            target = Path(sys.executable).resolve().parent
            helper = target / "FiercyUpdater.exe"
            command = [str(helper)]
            mode, entry = "frozen", "FiercyLauncher.exe"
        else:
            target = ROOT
            helper = target / "update_helper.py"
            command = [sys.executable, str(helper)]
            mode, entry = "source", "main.py"
        if not helper.is_file():
            self._update_download_failed(
                "Не найден помощник обновления. Для EXE положи FiercyUpdater.exe рядом с FiercyLauncher.exe; для исходников нужен update_helper.py.")
            return
        command += ["--archive", self._update_archive, "--target", str(target),
                    "--parent-pid", str(os.getpid()), "--mode", mode, "--entry", entry]
        try:
            subprocess.Popen(command, cwd=str(target), close_fds=(os.name != "nt"))
            self._allow_update_close = True
            log.info("Запущен помощник применения обновления: %s", self._update_archive)
            QTimer.singleShot(250, self.close)
        except Exception as exc:
            self._update_download_failed(str(exc))

    def load_static_content(self):
        if self.content_worker and self.content_worker.isRunning():
            return
        self.refresh_content_button.setEnabled(False)
        self.content_worker = StaticContentWorker(self)
        self.content_worker.loaded.connect(self._content_loaded)
        self.content_worker.failed.connect(self._content_failed)
        self.content_worker.start()

    def _refresh_minimum_version_gate(self, actual_release_version: str = ""):
        minimum = str(self.remote_launcher_config.get("minimum_version", "")).strip()
        self.minimum_version_block = False
        if not minimum or not actual_release_version:
            return
        try:
            required = Version(minimum)
            published = Version(str(actual_release_version).lstrip("vV"))
            if required > published:
                log.error("Отклонена некорректная minimum_version=%s: последняя опубликованная версия GitHub — %s.",
                          minimum, actual_release_version)
                return
            self.minimum_version_block = Version(LAUNCHER_VERSION) < required
        except InvalidVersion:
            log.warning("Некорректная версия в удалённой политике обновления: %s", minimum)

    def _content_loaded(self, data: dict):
        self.refresh_content_button.setEnabled(True)
        launcher_data = data.get("launcher", {})
        self.remote_launcher_config = launcher_data.get("launcher", {}) if isinstance(launcher_data, dict) else {}
        self.remote_versions_config = data.get("versions", {}) if isinstance(data.get("versions", {}), dict) else {}
        self.maintenance_mode = bool(self.remote_launcher_config.get("maintenance_mode", False))
        # A static JSON file alone is not authoritative enough to lock the game.
        # The minimum version is enforced only after it is confirmed against the
        # actual latest GitHub Release metadata.
        self.minimum_version_block = False
        known_release = str(getattr(self, "_latest_release_version", "") or "")
        self._refresh_minimum_version_gate(known_release)
        blocked = self.maintenance_mode or self.minimum_version_block
        self.install_button.setEnabled(not blocked and not (self.install_worker and self.install_worker.isRunning()))
        self.play_button.setEnabled(not blocked and not (self.launch_worker and self.launch_worker.isRunning()))
        if hasattr(self, "install_profile_button"):
            self.install_profile_button.setEnabled(
                not blocked and self._has_active_profile()
                and not (self.install_worker and self.install_worker.isRunning())
            )
        if self.versions:
            self._populate_version_combo()
        ui_config = launcher_data.get("ui", {}) if isinstance(launcher_data, dict) else {}
        banner_url = str(ui_config.get("banner_url", "")) if isinstance(ui_config, dict) else ""
        self._load_promo_banner(banner_url.strip())
        if self.maintenance_mode:
            announcement = str(self.remote_launcher_config.get("announcement", "Техническое обслуживание"))
            self.news_label.setText("ТЕХНИЧЕСКИЕ РАБОТЫ\n" + announcement)
            self._set_status("объявлено обслуживание")
            return
        if self.minimum_version_block:
            minimum = str(self.remote_launcher_config.get("minimum_version", "последняя версия"))
            self.news_label.setText(
                "ТРЕБУЕТСЯ ОБНОВЛЕНИЕ ЛАУНЧЕРА\n"
                f"Для продолжения нужна версия {minimum}. Открой раздел «Обновления и логи»."
            )
            self._set_status("требуется обновление")
            return
        news = data.get("news", {})
        posts = news.get("items", []) if isinstance(news, dict) else []
        if posts:
            lines = []
            announcement = str(self.remote_launcher_config.get("announcement", "")).strip()
            if announcement:
                lines.append("ОБЪЯВЛЕНИЕ\n" + announcement)
            for item in posts[:8]:
                title = str(item.get("title", "Новость"))[:120]
                body = str(item.get("text", ""))[:500]
                date = str(item.get("date", ""))[:24]
                lines.append(f"• {title}" + (f"  ·  {date}" if date else "") + (f"\n  {body}" if body else ""))
            self.news_label.setText("\n\n".join(lines))
        else:
            self.news_label.setText("Пока нет объявлений. Добавь новости в content/news.json репозитория GitHub.")
        self._set_status("контент GitHub обновлён")

    def _policy_message(self) -> str:
        if self.maintenance_mode:
            announcement = str(self.remote_launcher_config.get("announcement", "Технические работы."))
            return "Игровые операции временно отключены публикацией launcher.json.\n\n" + announcement
        minimum = str(self.remote_launcher_config.get("minimum_version", "последняя версия"))
        return f"Для продолжения требуется FiercyLauncher {minimum}. Открой «Обновления и логи» и установи обновление."

    def _load_promo_banner(self, url: str):
        if not url:
            self.promo_banner.hide()
            self.promo_banner.clear()
            self._banner_pixmap = QPixmap()
            return
        try:
            self.banner_worker = RemoteImageWorker(url, self)
            self._retain_worker(self.banner_worker)
            self.banner_worker.loaded.connect(self._promo_banner_loaded)
            self.banner_worker.failed.connect(lambda message: log.debug("Промо-баннер не загружен: %s", message))
            self.banner_worker.start()
        except ValueError as exc:
            self.promo_banner.hide()
            log.warning("Неверная ссылка промо-баннера: %s", exc)

    def _promo_banner_loaded(self, raw: bytes):
        image = QImage()
        if not image.loadFromData(raw):
            log.warning("GitHub content banner: неподдерживаемый формат изображения")
            return
        self._banner_pixmap = QPixmap.fromImage(image)
        self._resize_promo_banner()

    def _resize_promo_banner(self):
        if self._banner_pixmap.isNull():
            return
        size = self.promo_banner.size()
        if size.width() < 10 or size.height() < 10:
            return
        scaled = self._banner_pixmap.scaled(size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self.promo_banner.setPixmap(scaled)
        self.promo_banner.show()

    def _content_failed(self, message: str):
        self.refresh_content_button.setEnabled(True)
        self.news_label.setText(
            "Не удалось обновить новости. Проверь подключение к GitHub или открой репозиторий позже.")
        log.warning("Static content: %s", message)

    # -------------------------- Logs / close --------------------------
    def _game_logs_directory(self) -> Path:
        # Обычная игра пишет логи в корень .minecraft, сборка — в свою папку.
        return self._instance_dir() if self._has_active_profile() else self.game_root

    def open_game_logs_folder(self):
        self._open_folder(self._game_logs_directory() / "logs")

    def _refresh_logs(self):
        if not hasattr(self, "log_view") or self.stack.currentIndex() != 4:
            return
        launcher_path = log_file()
        game_path = self._game_logs_directory() / "logs" / "latest.log"
        for path, viewer, empty_text in (
                (launcher_path, self.log_view, "Лог лаунчера пока пуст."),
                (game_path, self.game_log_view, "Minecraft ещё не создавал latest.log в этой папке игры."),
        ):
            try:
                with path.open("rb") as handle:
                    handle.seek(0, os.SEEK_END)
                    size = handle.tell()
                    handle.seek(max(0, size - 512 * 1024), os.SEEK_SET)
                    tail = handle.read().decode("utf-8", errors="replace")
                lines = tail.splitlines()[-180:]
                text = "\n".join(lines) if lines else empty_text
                if viewer.toPlainText() != text:
                    viewer.setPlainText(text)
                    cursor = viewer.textCursor()
                    cursor.movePosition(cursor.End)
                    viewer.setTextCursor(cursor)
            except OSError:
                viewer.setPlainText(empty_text)

    def open_log_folder(self):
        self._open_folder(user_data_dir() / "logs")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        width = event.size().width()
        if hasattr(self, "appearance_manager"):
            # Перестраиваем QSS только при переходе через breakpoint, чтобы
            # не гонять полный рендер стилей на каждом пикселе resize.
            breakpoint = 0 if width >= 1240 else (1 if width >= 1020 else (2 if width >= 850 else 3))
            if getattr(self, "_responsive_breakpoint", None) != breakpoint:
                self._responsive_breakpoint = breakpoint
                self.apply_theme()
        if hasattr(self, "wallpaper_label"):
            self.wallpaper_label.update_parent_geometry()
        details_page = getattr(self, "modrinth_details_page", None)
        if details_page is not None:
            details_page.update_preview_geometry()
        if hasattr(self, "promo_banner"):
            self._resize_promo_banner()
        if hasattr(self, "activity_drawer") and self.activity_drawer.isVisible():
            self._position_activity_drawer()
        if hasattr(self, "toast") and self.toast.isVisible():
            self.toast.reposition()

    def closeEvent(self, event):
        if self._hotkey_filter_installed and QApplication.instance() is not None:
            QApplication.instance().removeEventFilter(self)
            self._hotkey_filter_installed = False
        if self._allow_update_close:
            event.accept()
            return
        if self.stack.currentIndex() == getattr(self, "settings_page_index", 3) and self._settings_dirty:
            self._notify("Настройки не сохранены",
                         "Сначала нажми «Сохранить все настройки». Закрыть лаунчер с несохранёнными изменениями нельзя.",
                         "warning", 7000)
            event.ignore()
            return
        if self.download_worker and self.download_worker.isRunning():
            self.download_worker.cancel()
            self._notify("Отмена загрузки", "Загрузка отменяется. Закрой лаунчер после завершения операции.", "info",
                         6000)
            event.ignore()
            return
        active = [worker for worker in self.workers + [self.version_worker, self.install_worker,
                                                       self.launch_worker, self.release_worker, self.content_worker,
                                                       self.banner_worker,
                                                       self.mod_search_worker, self.mod_details_worker,
                                                       self.mod_install_worker, self.modpack_worker,
                                                       *list(self._mod_install_active.values()),
                                                       *list(self.mod_image_workers),
                                                       self.local_import_worker, self.storage_worker]
                  if worker is not None and worker.isRunning()]
        if active:
            names = []
            for worker in active:
                if worker is self.install_worker:
                    names.append("установка Minecraft")
                elif worker is self.launch_worker:
                    names.append("проверка/запуск Minecraft")
                else:
                    names.append("сетевой запрос")
            self._notify(
                "Операция ещё выполняется",
                "Сначала дождись завершения: " + ", ".join(sorted(set(names))) +
                ". Это нужно, чтобы не повредить файлы игры.", "warning", 6500
            )
            event.ignore()
            return
        event.accept()