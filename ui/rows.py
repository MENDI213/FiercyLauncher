"""Карточки-строки списков: сборки и моды."""
from __future__ import annotations

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout

from core.fiercy_pack import PACK_ID


class ProfileRow(QFrame):
    """Строка сборки в списке «Мои сборки». Состояние selected управляет подсветкой."""

    def __init__(self, profile: dict, selected: bool = False, parent=None):
        super().__init__(parent)
        self.setObjectName("ProfileRow")
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_Hover, True)
        self.setMinimumHeight(50)
        self.setProperty("selected", bool(selected))
        profile_id = str(profile.get("id", ""))
        version = str(profile.get("minecraft_version") or "—")
        loader = str(profile.get("loader", "vanilla")).upper()
        loader_version = str(profile.get("loader_version", "")).strip()
        installed = bool(profile.get("installed_version_id"))
        is_zombi = profile.get("kind") == PACK_ID
        row = QHBoxLayout(self)
        row.setContentsMargins(8, 6, 10, 6)
        row.setSpacing(10)
        glyph = QLabel("FZ" if is_zombi else "MC")
        glyph.setObjectName("GlyphZombi" if is_zombi else "Glyph")
        glyph.setAlignment(Qt.AlignCenter)
        glyph.setFixedSize(36, 36)
        row.addWidget(glyph)
        col = QVBoxLayout()
        col.setSpacing(2)
        name = QLabel(str(profile.get("name", "Без названия")))
        name.setObjectName("RowTitle")
        meta = QLabel(f"{version}  ·  {loader.title()}")
        meta.setObjectName("Muted")
        col.addWidget(name)
        col.addWidget(meta)
        row.addLayout(col, 1)
        dot = QLabel("●")
        dot.setObjectName("StatusDot")
        dot.setProperty("ok", installed)
        dot.setToolTip("Установлена" if installed else "Не установлена")
        row.addWidget(dot, 0, Qt.AlignVCenter)
        self.profile_id = profile_id

    def set_selected(self, selected: bool) -> None:
        self.setProperty("selected", bool(selected))
        self.style().unpolish(self)
        self.style().polish(self)
