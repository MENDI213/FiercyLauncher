"""Вкладка «FiercyCity»: каталог проектов и управление FiercyZombi."""
from __future__ import annotations

import logging

from PyQt5.QtCore import QRectF, Qt
from PyQt5.QtGui import QBrush, QLinearGradient, QPainter, QPen, QRadialGradient
from PyQt5.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QStackedWidget, QVBoxLayout, QWidget)

from animations.transitions import TransitionStack
from services.fiercycity_catalog import CatalogError, load_catalog
from styles import theme_state as theme
from utils.resources import content
from widgets.buttons import Chip, PlayButton
from widgets.cards import Card, Divider, EmptyState, FlowGrid, InfoBanner, SectionCard, SettingRow, StatTile
from widgets.helpers import rounded_path
from widgets.icons import icon_pixmap
from widgets.progress import GlowProgressBar

log = logging.getLogger("fiercy.ui.city")

# Градиенты обложек по идентификатору сборки; для остальных — палитра темы.
COVERS = {"fiercyzombi": ("#5A1625", "#D44C55", "#EF9B55")}
CAPABILITIES = (("mods", "Управление модами", "package"), ("resourcepacks", "Ресурспаки", "image"),
                ("servers", "Серверы", "globe"), ("configs", "Конфигурации", "sliders"),
                ("updates", "Обновления", "refresh"), ("remove", "Удаление сборки", "trash"))


class CoverCard(Card):
    """Карточка проекта с градиентной обложкой."""

    def __init__(self, build: dict, on_open, parent=None):
        super().__init__(parent, interactive=True)
        self._cover = COVERS.get(str(build.get("id")))
        self._build = build
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        cover = QWidget()
        cover.setFixedHeight(116)
        cover.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        box.addWidget(cover)
        body = QVBoxLayout()
        body.setContentsMargins(18, 14, 18, 16)
        body.setSpacing(8)
        name = QLabel(str(build.get("name", "Сборка"))[:80])
        name.setObjectName("CardTitle")
        desc = QLabel(str(build.get("description", ""))[:320])
        desc.setObjectName("Muted")
        desc.setWordWrap(True)
        body.addWidget(name)
        body.addWidget(desc)
        chips = QHBoxLayout()
        chips.setSpacing(6)
        for value in (str(build.get("minecraft", "")), str(build.get("loader", ""))):
            if value:
                chips.addWidget(Chip(value[:48], "accent" if value == build.get("minecraft") else "neutral"))
        chips.addStretch(1)
        body.addLayout(chips)
        caps = build.get("capabilities", {}) if isinstance(build.get("capabilities"), dict) else {}
        enabled = [label for key, label in (("mods", "Моды"), ("resourcepacks", "Ресурспаки"),
                                            ("servers", "Серверы"), ("configs", "Конфиги")) if caps.get(key)]
        if enabled:
            lab = QLabel("  ·  ".join(enabled))
            lab.setObjectName("SmallNote")
            body.addWidget(lab)
        button = QLabel("Открыть  →")
        button.setObjectName("Eyebrow")
        body.addWidget(button)
        box.addLayout(body)
        self._open = on_open

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.pos()):
            self._open()
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = float(theme.radius("card_radius", 20))
        rect = QRectF(1, 1, self.width() - 2, 116)
        clip = rounded_path(QRectF(self.rect()).adjusted(1, 1, -1, -1), r)
        p.setClipPath(clip)
        grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
        if self._cover:
            for stop, col in zip((0, 0.55, 1), self._cover):
                grad.setColorAt(stop, __import__("PyQt5.QtGui", fromlist=["QColor"]).QColor(col))
        else:
            grad.setColorAt(0, theme.qcolor("accent", 0.85))
            grad.setColorAt(1, theme.qcolor("accent2", 0.85))
        p.fillRect(rect, QBrush(grad))
        glow = QRadialGradient(rect.right() - 40, rect.top() + 10, 160)
        glow.setColorAt(0, theme.qcolor("text", 0.22))
        glow.setColorAt(1, theme.qcolor("text", 0.0))
        p.fillRect(rect, QBrush(glow))
        p.setPen(theme.qcolor("button_text", 0.95))
        font = p.font()
        font.setPointSizeF(26)
        font.setBold(True)
        p.setFont(font)
        initials = "".join(w[0] for w in str(self._build.get("name", "FC")).replace("-", " ").split()[:2]).upper() or "FC"
        p.drawText(rect.adjusted(20, 0, 0, 0), Qt.AlignVCenter | Qt.AlignLeft, initials[:3])
        p.end()


class DetailHero(Card):
    """Шапка проекта: градиент обложки, название, бейджи."""

    def __init__(self, title: str, subtitle: str, cover: tuple | None, badges: list[str], parent=None):
        super().__init__(parent, hero=True)
        self._cover = cover
        box = QHBoxLayout(self)
        box.setContentsMargins(28, 24, 28, 24)
        box.setSpacing(20)
        emblem = QLabel("".join(w[0] for w in title.split()[:2]).upper() or "FC")
        emblem.setFixedSize(84, 84)
        emblem.setAlignment(Qt.AlignCenter)
        emblem.setObjectName("GlyphZombi" if cover else "Glyph")
        emblem.setStyleSheet("font-size: 26pt; border-radius: 22px;")
        box.addWidget(emblem, 0, Qt.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(8)
        row = QHBoxLayout()
        row.setSpacing(10)
        name = QLabel(title)
        name.setObjectName("HeroTitle")
        row.addWidget(name)
        official = QLabel("ОФИЦИАЛЬНАЯ СБОРКА")
        official.setObjectName("Pill")
        row.addWidget(official, 0, Qt.AlignVCenter)
        row.addStretch(1)
        col.addLayout(row)
        sub = QLabel(subtitle)
        sub.setObjectName("HeroSub")
        sub.setWordWrap(True)
        col.addWidget(sub)
        chips = QHBoxLayout()
        chips.setSpacing(8)
        for b in badges:
            chips.addWidget(Chip(b, "accent"))
        chips.addStretch(1)
        col.addLayout(chips)
        box.addLayout(col, 1)

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = float(theme.radius("card_radius", 20)) + 4
        path = rounded_path(QRectF(self.rect()).adjusted(1, 1, -1, -1), r)
        p.setClipPath(path)
        from PyQt5.QtGui import QColor
        c0, c1 = (QColor(self._cover[0]), QColor(self._cover[2])) if self._cover else (
            theme.qcolor("accent"), theme.qcolor("accent2"))
        grad = QLinearGradient(0, 0, self.width(), self.height())
        c0.setAlphaF(0.34)
        c1.setAlphaF(0.12)
        grad.setColorAt(0, c0)
        grad.setColorAt(1, c1)
        p.fillRect(self.rect(), QBrush(grad))
        p.end()


def build_city_page(win) -> QWidget:
    catalog_path = content("fiercycity", "catalog.json")
    try:
        builds = load_catalog(catalog_path)["builds"]
    except (CatalogError, OSError, KeyError) as exc:
        log.warning("Каталог FiercyCity недоступен: %s", exc)
        builds = []
    win.city_builds_by_id = {str(item["id"]): item for item in builds}

    stack = TransitionStack()
    stack.setObjectName("FiercyCityWorkspace")

    # ── 0: каталог ───────────────────────────────────────────────────────
    scroll, layout = win._scroll_page()
    layout.addWidget(win._heading("FIERCY", "FiercyCity"))
    layout.addWidget(Chip(f"{len(builds)} в каталоге", "accent"), 0, Qt.AlignLeft)
    if builds:
        grid = FlowGrid(min_item_width=320, spacing=16, max_columns=3)
        grid.set_items([CoverCard(b, lambda bid=str(b["id"]): win._select_fiercycity_build(bid)) for b in builds])
        layout.addWidget(grid)
    else:
        empty = EmptyState("globe", "Каталог пока пуст", "Добавь проекты в content/fiercycity/catalog.json.")
        layout.addWidget(empty)
    layout.addStretch(1)
    win.city_catalog_scroll = scroll

    # ── 1: FiercyZombi ───────────────────────────────────────────────────
    win.city_detail_scroll = _build_zombi(win)
    # ── 2: прочие проекты ────────────────────────────────────────────────
    win.city_generic_detail_scroll, generic = win._scroll_page()
    win.city_generic_detail_layout = generic
    back = win._button("К каталогу", ghost=True, icon="arrow-left")
    back.clicked.connect(lambda: stack.setCurrentIndex(0))
    generic.addWidget(back, 0, Qt.AlignLeft)

    stack.addWidget(scroll)
    stack.addWidget(win.city_detail_scroll)
    stack.addWidget(win.city_generic_detail_scroll)
    win.city_workspace_stack = stack
    selected = str(win.settings.value("city/selected_build_id", ""))
    if selected in win.city_builds_by_id:
        win._show_fiercycity_build(selected)
    return stack


def _build_zombi(win) -> QWidget:
    scroll, layout = win._scroll_page()
    back = win._button("К каталогу", ghost=True, icon="arrow-left")
    back.clicked.connect(lambda: win.city_workspace_stack.setCurrentIndex(0))
    layout.addWidget(back, 0, Qt.AlignLeft)
    layout.addWidget(DetailHero("FiercyZombi", "Зомби-выживание с TACZ",
                                COVERS["fiercyzombi"], ["MINECRAFT 1.21.1", "NEOFORGE 21.1.268", "JAVA 21"]))

    # Панель состояния + главное действие
    panel = Card()
    pb = QVBoxLayout(panel)
    pb.setContentsMargins(22, 18, 22, 20)
    pb.setSpacing(12)
    head = QLabel("СОСТОЯНИЕ")
    head.setObjectName("Eyebrow")
    pb.addWidget(head)
    win.fiercyzombi_status = QLabel("Сборка не установлена.")
    win.fiercyzombi_status.setObjectName("StatusText")
    win.fiercyzombi_status.setWordWrap(True)
    pb.addWidget(win.fiercyzombi_status)
    win.fiercyzombi_progress = GlowProgressBar()
    win.fiercyzombi_progress.setRange(0, 100)
    win.fiercyzombi_progress.hide()
    pb.addWidget(win.fiercyzombi_progress)
    win.fiercyzombi_play_button = PlayButton("Играть")
    win.fiercyzombi_play_button.setIconName("play")
    win.fiercyzombi_play_button.setEnabled(False)
    win.fiercyzombi_play_button.clicked.connect(win.play_fiercyzombi)
    pb.addWidget(win.fiercyzombi_play_button)
    acts = QGridLayout()
    acts.setHorizontalSpacing(10)
    acts.setVerticalSpacing(10)
    win.fiercyzombi_install_button = win._button("Проверить обновления", primary=True, icon="refresh")
    win.fiercyzombi_install_button.clicked.connect(win.install_fiercyzombi)
    win.fiercyzombi_verify_button = win._button("Проверить файлы", icon="shield")
    win.fiercyzombi_verify_button.setToolTip("Сверить контрольные суммы файлов с актуальным манифестом и восстановить повреждённые.")
    win.fiercyzombi_verify_button.clicked.connect(win.verify_fiercyzombi_files)
    win.fiercyzombi_open_folder_button = win._button("Открыть папку", icon="folder")
    win.fiercyzombi_open_folder_button.clicked.connect(win.open_fiercyzombi_folder)
    win.fiercyzombi_cancel_button = win._button("Отменить операцию", danger=True)
    win.fiercyzombi_cancel_button.clicked.connect(win.cancel_fiercyzombi)
    win.fiercyzombi_cancel_button.hide()
    for i, b in enumerate((win.fiercyzombi_install_button, win.fiercyzombi_verify_button,
                           win.fiercyzombi_open_folder_button, win.fiercyzombi_cancel_button)):
        acts.addWidget(b, 0, i)
        acts.setColumnStretch(i, 1)
    pb.addLayout(acts)
    layout.addWidget(panel)

    # Обслуживание
    maint = SectionCard("Обслуживание", "", "shield")
    win.fiercyzombi_reset_button = win._button("Сбросить", danger=True, icon="refresh")
    win.fiercyzombi_reset_button.setEnabled(False)
    win.fiercyzombi_reset_button.clicked.connect(win.reset_fiercyzombi_settings)
    win.fiercyzombi_full_reset_button = win._button("Полный сброс", danger=True, icon="trash")
    win.fiercyzombi_full_reset_button.setEnabled(False)
    win.fiercyzombi_full_reset_button.clicked.connect(win.full_reset_fiercyzombi)
    maint.body.addWidget(SettingRow("Сброс настроек", "config, kubejs и options.txt", win.fiercyzombi_reset_button))
    maint.body.addWidget(Divider())
    maint.body.addWidget(SettingRow("Полный сброс", "С резервной копией", win.fiercyzombi_full_reset_button))
    layout.addWidget(maint)

    folder = SectionCard("Папка сборки", "", "folder")
    win.fiercyzombi_folder_label = QLabel("Папка появится после установки сборки.")
    win.fiercyzombi_folder_label.setObjectName("Muted")
    win.fiercyzombi_folder_label.setWordWrap(True)
    win.fiercyzombi_folder_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
    folder.body.addWidget(win.fiercyzombi_folder_label)
    layout.addWidget(folder)
    layout.addStretch(1)
    return scroll


def fill_generic_detail(win, build_id: str) -> None:
    """Страница проекта без собственного исполнителя: честно показывает метаданные каталога."""
    build = win.city_builds_by_id.get(build_id, {})
    layout = win.city_generic_detail_layout
    while layout.count() > 1:
        item = layout.takeAt(1)
        if item.widget() is not None:
            item.widget().deleteLater()
    manifest = build.get("manifest") if isinstance(build.get("manifest"), dict) else {}
    layout.addWidget(DetailHero(str(build.get("name", "Сборка")), str(build.get("description", "")), None,
                                [str(v) for v in (build.get("minecraft"), build.get("loader")) if v]))
    info = SectionCard("Параметры проекта", "", "info")
    for label, value in (("Minecraft", build.get("minecraft", "—")), ("Загрузчик", build.get("loader", "—")),
                         ("Источник", manifest.get("provider", "не указан"))):
        info.body.addWidget(SettingRow(label, "", QLabel(str(value))))
    layout.addWidget(info)
    caps = build.get("capabilities", {})
    if isinstance(caps, dict):
        card = SectionCard("Возможности сборки", "", "spark")
        grid = FlowGrid(min_item_width=210, spacing=10, max_columns=3)
        grid.set_items([StatTile(label, "Доступно" if caps[key] else "Нет", icon)
                        for key, label, icon in CAPABILITIES if key in caps])
        card.body.addWidget(grid)
        layout.addWidget(card)
    layout.addWidget(InfoBanner("Карточка каталога загружена. Для этой сборки ещё не подключён исполнитель операций — "
                                "она не будет выдана за установленную или готовую к запуску.", "info"))
    layout.addStretch(1)
