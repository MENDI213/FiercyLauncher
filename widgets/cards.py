"""Карточки и композиционные блоки страниц."""
from __future__ import annotations

from PyQt5.QtCore import QRectF, Qt, QSize, QTimer
from PyQt5.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPen
from PyQt5.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout,
                             QWidget)

from animations import easing
from animations.animator import Tween
from styles import theme_state as theme
from widgets.helpers import rounded_path
from widgets.icons import icon_pixmap


def _label(text: str, name: str = "", wrap: bool = False) -> QLabel:
    lab = QLabel(text)
    if name:
        lab.setObjectName(name)
    lab.setWordWrap(wrap)
    return lab


class Card(QFrame):
    """Базовая поверхность. interactive=True добавляет плавный hover-подъём границы."""

    def __init__(self, parent=None, interactive: bool = False, hero: bool = False):
        super().__init__(parent)
        self.setObjectName("HeroCard" if hero else "Card")
        self._interactive = interactive
        self._hover = Tween(self, 180, 0.0, lambda _v: self.update())
        if interactive:
            self.setAttribute(Qt.WA_Hover, True)
            self.setCursor(Qt.PointingHandCursor)

    def enterEvent(self, e):
        if self._interactive:
            self._hover.to(1.0)
        super().enterEvent(e)

    def leaveEvent(self, e):
        if self._interactive:
            self._hover.to(0.0)
        super().leaveEvent(e)

    def paintEvent(self, e):
        super().paintEvent(e)
        if self._hover.value > 0.01:
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing, True)
            r = float(theme.radius("card_radius", 20))
            p.setPen(QPen(theme.qcolor("accent", 0.55 * self._hover.value), 1.2))
            p.setBrush(Qt.NoBrush)
            p.drawPath(rounded_path(QRectF(self.rect()).adjusted(0.6, 0.6, -0.6, -0.6), r))
            p.end()


class SectionCard(Card):
    """Карточка с заголовком, описанием и опциональной иконкой. Контент — в .body."""

    def __init__(self, title: str = "", description: str = "", icon: str = "", parent=None,
                 interactive: bool = False):
        super().__init__(parent, interactive)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 18, 20, 18)
        outer.setSpacing(12)
        if title:
            head = QHBoxLayout()
            head.setSpacing(12)
            if icon:
                self.icon_label = QLabel()
                self.icon_label.setFixedSize(34, 34)
                self.icon_label.setAlignment(Qt.AlignCenter)
                self.icon_label.setObjectName("CardIcon")
                self.icon_label.setPixmap(icon_pixmap(icon, 18, theme.qcolor("accent2")))
                head.addWidget(self.icon_label)
            texts = QVBoxLayout()
            texts.setSpacing(2)
            self.title_label = _label(title, "CardTitle")
            texts.addWidget(self.title_label)
            if description:
                # Подробности — всплывающей подсказкой, а не стеной текста под заголовком.
                self.title_label.setToolTip(description)
                if hasattr(self, "icon_label"):
                    self.icon_label.setToolTip(description)
            head.addLayout(texts, 1)
            self.header_row = head
            outer.addLayout(head)
        self.body = QVBoxLayout()
        self.body.setSpacing(10)
        self.body.setContentsMargins(0, 0, 0, 0)
        outer.addLayout(self.body)

    # Совместимость с прежним `_section_card` → (card, layout)
    def parts(self):
        return self, self.body


class PageHeader(QWidget):
    """Заголовок страницы: eyebrow, крупный титул, описание и слот действий справа."""

    def __init__(self, eyebrow: str, title: str, description: str = "", parent=None):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 2)
        row.setSpacing(16)
        col = QVBoxLayout()
        col.setSpacing(3)
        col.addWidget(_label(eyebrow.upper(), "Eyebrow"))
        col.addWidget(_label(title, "PageHeading"))
        if description:
            col.addWidget(_label(description, "Muted", True))
        row.addLayout(col, 1)
        self.actions = QHBoxLayout()
        self.actions.setSpacing(8)
        row.addLayout(self.actions)


class EmptyState(QWidget):
    """Пустое состояние с иконкой, текстом и необязательной кнопкой действия."""

    def __init__(self, icon: str, title: str, text: str = "", parent=None):
        super().__init__(parent)
        box = QVBoxLayout(self)
        box.setContentsMargins(24, 28, 24, 28)
        box.setSpacing(8)
        box.setAlignment(Qt.AlignCenter)
        self.icon = QLabel()
        self.icon.setAlignment(Qt.AlignCenter)
        self.icon.setFixedSize(64, 64)
        self.icon.setObjectName("EmptyIcon")
        self.icon.setPixmap(icon_pixmap(icon, 28, theme.qcolor("muted")))
        box.addWidget(self.icon, 0, Qt.AlignCenter)
        self.title = _label(title, "EmptyTitle")
        self.title.setAlignment(Qt.AlignCenter)
        box.addWidget(self.title)
        self.text = _label(text, "Muted", True)
        self.text.setAlignment(Qt.AlignCenter)
        self.text.setMaximumWidth(420)
        box.addWidget(self.text, 0, Qt.AlignCenter)
        self.action_row = QHBoxLayout()
        self.action_row.setAlignment(Qt.AlignCenter)
        box.addLayout(self.action_row)

    def set_text(self, title: str, text: str = "") -> None:
        self.title.setText(title)
        self.text.setText(text)


class Skeleton(QWidget):
    """Заглушка загрузки с бегущим бликом."""

    def __init__(self, height: int = 16, radius: int = 8, parent=None):
        super().__init__(parent)
        self.setFixedHeight(height)
        self._radius = radius
        self._phase = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._tick)

    def _tick(self):
        self._phase = (self._phase + 0.025) % 1.5
        self.update()

    def showEvent(self, e):
        super().showEvent(e)
        if theme.animations_enabled():
            self._timer.start()

    def hideEvent(self, e):
        self._timer.stop()
        super().hideEvent(e)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect())
        base = theme.mix(theme.qcolor("panel_alt"), theme.qcolor("border"), 0.35)
        p.setPen(Qt.NoPen)
        p.setBrush(base)
        p.drawRoundedRect(rect, self._radius, self._radius)
        x = (self._phase - 0.25) * rect.width() * 1.4
        g = QLinearGradient(x - 60, 0, x + 60, 0)
        g.setColorAt(0, theme.qcolor("text", 0))
        g.setColorAt(0.5, theme.qcolor("text", 0.07))
        g.setColorAt(1, theme.qcolor("text", 0))
        p.setBrush(QBrush(g))
        p.drawRoundedRect(rect, self._radius, self._radius)
        p.end()


class InfoBanner(QFrame):
    """Строка-сообщение: info / success / warning / danger."""

    ICONS = {"info": "info", "success": "check", "warning": "alert", "danger": "alert"}

    def __init__(self, text: str = "", kind: str = "info", parent=None):
        super().__init__(parent)
        self.setObjectName("InfoBanner")
        row = QHBoxLayout(self)
        row.setContentsMargins(14, 10, 14, 10)
        row.setSpacing(10)
        self.icon = QLabel()
        self.icon.setFixedSize(20, 20)
        row.addWidget(self.icon, 0, Qt.AlignTop)
        self.label = _label(text, "", True)
        row.addWidget(self.label, 1)
        self.set_kind(kind)

    def set_kind(self, kind: str) -> None:
        self.setProperty("kind", kind)
        color = {"info": "accent2", "success": "success", "warning": "danger", "danger": "danger"}.get(kind, "accent2")
        self.icon.setPixmap(icon_pixmap(self.ICONS.get(kind, "info"), 18, theme.qcolor(color)))
        self.style().unpolish(self)
        self.style().polish(self)

    def set_text(self, text: str) -> None:
        self.label.setText(text)


class StatTile(QFrame):
    """Небольшая плитка «значение + подпись» для сводок."""

    def __init__(self, caption: str, value: str = "—", icon: str = "", parent=None):
        super().__init__(parent)
        self.setObjectName("StatTile")
        row = QHBoxLayout(self)
        row.setContentsMargins(14, 12, 14, 12)
        row.setSpacing(12)
        if icon:
            ic = QLabel()
            ic.setFixedSize(32, 32)
            ic.setAlignment(Qt.AlignCenter)
            ic.setObjectName("CardIcon")
            ic.setPixmap(icon_pixmap(icon, 16, theme.qcolor("accent2")))
            row.addWidget(ic)
        col = QVBoxLayout()
        col.setSpacing(0)
        self.caption = _label(caption.upper(), "Eyebrow")
        self.value = _label(value, "StatValue")
        col.addWidget(self.caption)
        col.addWidget(self.value)
        row.addLayout(col, 1)

    def set_value(self, text: str) -> None:
        if self.value.text() != text:
            self.value.setText(text)
            self.value.setToolTip(text)
            if self.isVisible():
                from animations.animator import fade_in
                fade_in(self.value, 360)


class SettingRow(QWidget):
    """Строка настройки: название + описание слева, контрол справа (или снизу при stacked)."""

    def __init__(self, title: str, description: str = "", control: QWidget | None = None,
                 stacked: bool = False, parent=None):
        super().__init__(parent)
        self.setObjectName("SettingRow")
        text = QVBoxLayout()
        text.setSpacing(2)
        self.title = _label(title, "RowTitle", True)
        text.addWidget(self.title)
        if description:
            self.description = _label(description, "Muted", True)
            text.addWidget(self.description)
        if stacked:
            outer = QVBoxLayout(self)
            outer.setContentsMargins(0, 6, 0, 6)
            outer.setSpacing(8)
            outer.addLayout(text)
            if control is not None:
                outer.addWidget(control)
        else:
            outer = QHBoxLayout(self)
            outer.setContentsMargins(0, 6, 0, 6)
            outer.setSpacing(16)
            outer.addLayout(text, 1)
            if control is not None:
                outer.addWidget(control, 0, Qt.AlignVCenter | Qt.AlignRight)
        self.control = control


class Divider(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Divider")
        self.setFixedHeight(1)


class FlowGrid(QWidget):
    """Сетка карточек, сама подбирающая число колонок под ширину."""

    def __init__(self, min_item_width: int = 300, spacing: int = 14, max_columns: int = 4, parent=None):
        super().__init__(parent)
        self._min = min_item_width
        self._max_cols = max_columns
        self._items: list[QWidget] = []
        self._cols = 0
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(spacing)
        self._grid.setVerticalSpacing(spacing)

    def set_items(self, widgets: list[QWidget]) -> None:
        for w in self._items:
            self._grid.removeWidget(w)
            w.setParent(None)
            w.deleteLater()
        self._items = list(widgets)
        self._cols = 0
        self._reflow()

    def _reflow(self) -> None:
        spacing = self._grid.horizontalSpacing()
        cols = max(1, min(self._max_cols, (self.width() + spacing) // (self._min + spacing)))
        if cols == self._cols and self._grid.count() == len(self._items):
            return
        self._cols = cols
        for w in self._items:
            self._grid.removeWidget(w)
        for i, w in enumerate(self._items):
            self._grid.addWidget(w, i // cols, i % cols)
            w.show()
        for c in range(self._max_cols + 1):
            self._grid.setColumnStretch(c, 1 if c < cols else 0)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._reflow()


class ResponsiveColumns(QWidget):
    """Две колонки на широком окне, одна — на узком."""

    def __init__(self, left: QWidget, right: QWidget, ratio=(3, 2), threshold: int = 900,
                 spacing: int = 16, parent=None):
        super().__init__(parent)
        self._left, self._right = left, right
        self._ratio, self._threshold = ratio, threshold
        self._wide = None
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(spacing)
        self._grid.setVerticalSpacing(spacing)
        self._apply(True)

    def _apply(self, wide: bool) -> None:
        if wide == self._wide:
            return
        self._wide = wide
        self._grid.removeWidget(self._left)
        self._grid.removeWidget(self._right)
        for i in range(3):
            self._grid.setColumnStretch(i, 0)
            self._grid.setRowStretch(i, 0)
        if wide:
            self._grid.addWidget(self._left, 0, 0)
            self._grid.addWidget(self._right, 0, 1)
            self._grid.setColumnStretch(0, self._ratio[0])
            self._grid.setColumnStretch(1, self._ratio[1])
        else:
            self._grid.addWidget(self._left, 0, 0)
            self._grid.addWidget(self._right, 1, 0)
            self._grid.setColumnStretch(0, 1)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._apply(self.width() >= self._threshold)
