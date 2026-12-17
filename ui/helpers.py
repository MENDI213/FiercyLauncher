"""Общие конструкторы страниц (замена прежних приватных методов LauncherWindow)."""
from __future__ import annotations

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QScroller, QSizePolicy,
                             QVBoxLayout, QWidget)

from ui.controls import SmoothScrollArea
from widgets.buttons import FancyButton
from widgets.cards import Card, PageHeader, SectionCard


class PageHelpersMixin:
    """Методы-фабрики, на которые опираются страницы и часть логики окна."""

    def _card_widget(self, hero: bool = False) -> QFrame:
        return Card(hero=hero)

    def _scroll_page(self, margins=(2, 4, 8, 16), spacing: int = 16):
        scroll = SmoothScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.verticalScrollBar().setSingleStep(24)
        QScroller.grabGesture(scroll.viewport(), QScroller.TouchGesture)
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(*margins)
        layout.setSpacing(spacing)
        scroll.setWidget(page)
        return scroll, layout

    def _heading(self, eyebrow: str, title: str, description: str = "") -> PageHeader:
        return PageHeader(eyebrow, title, description)

    def _section_card(self, title: str, description: str = "", icon: str = ""):
        card = SectionCard(title, description, icon)
        return card, card.body

    def _button(self, text: str, primary: bool = False, danger: bool = False, icon: str = "",
                ghost: bool = False) -> FancyButton:
        button = FancyButton(text)
        button.setObjectName("PrimaryButton" if primary else ("DangerButton" if danger else (
            "GhostButton" if ghost else "SecondaryButton")))
        if icon:
            button.setIconName(icon)
        return button
