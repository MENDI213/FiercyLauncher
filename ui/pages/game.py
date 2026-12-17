"""Вкладка «Игра»: главный экран запуска."""
from __future__ import annotations

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QSizePolicy, QVBoxLayout, QWidget

from styles import theme_state as theme
from ui.controls import WheelSafeComboBox
from widgets.buttons import Chip, IconButton, PlayButton
from widgets.cards import ResponsiveColumns, SectionCard, StatTile, InfoBanner
from widgets.hero import FloatingEmblem, HeroBanner
from widgets.icons import icon_pixmap
from widgets.progress import GlowProgressBar
from PyQt5.QtGui import QIcon


def build_game_page(win) -> QWidget:
    scroll, layout = win._scroll_page(spacing=16)

    # ── Hero: что запускаем + главная кнопка ────────────────────────────
    hero = HeroBanner()
    hero.setMinimumHeight(300)
    box = QVBoxLayout(hero)
    box.setContentsMargins(32, 28, 32, 28)
    box.setSpacing(18)
    top = QHBoxLayout()
    top.setSpacing(24)
    titles = QVBoxLayout()
    titles.setSpacing(6)
    eyebrow = QLabel("ИГРА")
    eyebrow.setObjectName("Eyebrow")
    win.hero_title = QLabel("Выбери сборку")
    win.hero_title.setObjectName("HeroTitle")
    win.hero_title.setWordWrap(True)
    win.hero_subtitle = QLabel("")
    win.hero_subtitle.setObjectName("HeroSub")
    win.hero_subtitle.setWordWrap(True)
    chips = QHBoxLayout()
    chips.setSpacing(8)
    win.hero_chip_version = Chip("—", "accent")
    win.hero_chip_loader = Chip("—")
    win.hero_chip_ram = Chip("—")
    for chip in (win.hero_chip_version, win.hero_chip_loader, win.hero_chip_ram):
        chips.addWidget(chip)
    chips.addStretch(1)
    titles.addWidget(eyebrow)
    titles.addWidget(win.hero_title)
    titles.addWidget(win.hero_subtitle)
    titles.addSpacing(4)
    titles.addLayout(chips)
    titles.addStretch(1)
    top.addLayout(titles, 1)
    top.addWidget(FloatingEmblem(112), 0, Qt.AlignRight | Qt.AlignTop)
    box.addLayout(top, 1)

    pick = QHBoxLayout()
    pick.setSpacing(10)
    win.nickname_edit = QLineEdit(str(win.settings.value("profile/nickname", "")))
    win.nickname_edit.setPlaceholderText("Ник")
    win.nickname_edit.setMinimumHeight(48)
    win.nickname_edit.setFixedWidth(200)
    win.nickname_edit.addAction(QIcon(icon_pixmap("user", 18, theme.qcolor("muted"))), QLineEdit.LeadingPosition)
    pick.addWidget(win.nickname_edit)
    win.installed_combo = WheelSafeComboBox()
    win.installed_combo.setMinimumHeight(48)
    win.installed_combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    pick.addWidget(win.installed_combo, 1)
    win.refresh_installed_button = IconButton("refresh", 48, "Обновить список установленных версий")
    win.refresh_installed_button.clicked.connect(win._refresh_installed_versions)
    pick.addWidget(win.refresh_installed_button)
    box.addLayout(pick)

    win.play_button = PlayButton("ИГРАТЬ")
    win.play_button.setIconName("play")
    win.play_button.clicked.connect(win.launch_selected)
    box.addWidget(win.play_button)
    layout.addWidget(hero)

    # ── Сводка ───────────────────────────────────────────────────────────
    tiles = QHBoxLayout()
    tiles.setSpacing(12)
    win.tile_profiles = StatTile("Сборки", "0", "cube")
    win.tile_ram = StatTile("Память", "—", "cpu")
    win.tile_state = StatTile("Состояние", "Готов", "zap")
    for tile in (win.tile_profiles, win.tile_ram, win.tile_state):
        tiles.addWidget(tile, 1)
    layout.addLayout(tiles)

    # ── Установка + новости ──────────────────────────────────────────────
    install = SectionCard("Новая версия Minecraft", "", "download")
    row = QHBoxLayout()
    row.setSpacing(10)
    win.version_combo = WheelSafeComboBox()
    win.version_combo.setMinimumHeight(44)
    row.addWidget(win.version_combo, 1)
    win.refresh_versions_button = IconButton("refresh", 44, "Обновить список релизов Minecraft")
    win.refresh_versions_button.clicked.connect(win.load_versions)
    row.addWidget(win.refresh_versions_button)
    install.body.addLayout(row)
    win.install_progress = GlowProgressBar()
    win.install_progress.setRange(0, 100)
    win.install_progress.hide()
    install.body.addWidget(win.install_progress)
    win.install_status = QLabel("")
    win.install_status.setObjectName("Muted")
    win.install_status.setWordWrap(True)
    install.body.addWidget(win.install_status)
    buttons = QHBoxLayout()
    buttons.setSpacing(10)
    win.install_button = win._button("Установить", primary=True, icon="download")
    win.install_button.clicked.connect(win.install_selected)
    win.cancel_install_button = win._button("Отменить", danger=True)
    win.cancel_install_button.clicked.connect(win.cancel_install)
    win.cancel_install_button.hide()
    buttons.addWidget(win.install_button)
    buttons.addWidget(win.cancel_install_button)
    buttons.addStretch(1)
    install.body.addLayout(buttons)
    install.body.addStretch(1)

    from widgets.server_card import ServerCard
    server = ServerCard(win._notify, lambda: (win.remote_launcher_config or {}).get("server", {}))
    win.server_card = server
    quick = server

    layout.addWidget(ResponsiveColumns(install, quick, ratio=(1, 1), threshold=860))
    layout.addStretch(1)
    return scroll
