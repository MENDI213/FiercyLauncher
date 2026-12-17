from __future__ import annotations

from PyQt5.QtCore import QRect, QRectF, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QFont, QFontMetrics, QLinearGradient, QPainter, QPen
from PyQt5.QtWidgets import QFrame, QPushButton, QSizePolicy, QWidget

from animations import easing
from animations.animator import Tween
from styles import theme_state as theme
from widgets.helpers import rounded_path
from widgets.icons import icon_pixmap


class NavButton(QPushButton):
    """Пункт бокового меню: иконка + текст, плавный hover, компактный режим только с иконкой."""

    def __init__(self, text: str, icon_name: str, parent=None):
        super().__init__(parent)
        self._text, self._icon = text, icon_name
        self._active = False
        self._compact = False
        self._badge = 0
        self._kbd_focus = False
        self._hover = Tween(self, 150, 0.0, lambda _v: self.update())
        self._act = Tween(self, 260, 0.0, lambda _v: self.update(), easing.OUT)
        self.setObjectName("NavButton")
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAttribute(Qt.WA_Hover, True)
        self.setFixedHeight(46)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setToolTip(text)

    def set_active(self, active: bool, animate: bool = True) -> None:
        self._active = active
        if animate:
            self._act.to(1.0 if active else 0.0)
        else:
            self._act.jump(1.0 if active else 0.0)

    def setText(self, text: str) -> None:
        self._text = text
        self.setToolTip(text)
        self.update()

    def text(self) -> str:
        return self._text

    def set_compact(self, compact: bool) -> None:
        self._compact = compact
        self.update()

    def set_badge(self, count: int) -> None:
        self._badge = max(0, int(count))
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(200, 46)

    def enterEvent(self, e):
        self._hover.to(1.0)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover.to(0.0)
        super().leaveEvent(e)

    def focusInEvent(self, e):
        self._kbd_focus = e.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason, Qt.ShortcutFocusReason)
        super().focusInEvent(e)

    def focusOutEvent(self, e):
        self._kbd_focus = False
        super().focusOutEvent(e)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        h, a = self._hover.value, self._act.value
        radius = float(theme.radius("button_radius", 13))
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        if h > 0.01 and a < 0.99:
            p.fillPath(rounded_path(rect, radius), theme.qcolor("text", 0.055 * h * (1 - a)))
        color = theme.mix(theme.mix(theme.qcolor("muted"), theme.qcolor("text"), h), theme.qcolor("text"), a)
        icon_color = theme.mix(color, theme.qcolor("accent2"), a)
        s = 20
        x = rect.center().x() - s / 2.0 if self._compact else rect.left() + 16
        p.drawPixmap(int(x), int(rect.center().y() - s / 2.0), icon_pixmap(self._icon, s, icon_color, 2.0))
        if not self._compact:
            font = QFont(self.font())
            font.setWeight(QFont.DemiBold if a > 0.5 else QFont.Medium)
            p.setFont(font)
            p.setPen(color)
            tx = x + s + 12
            avail = int(rect.right() - tx - (34 if self._badge else 8))
            p.drawText(QRectF(tx, rect.top(), avail, rect.height()), Qt.AlignVCenter | Qt.AlignLeft,
                       QFontMetrics(font).elidedText(self._text, Qt.ElideRight, avail))
        if self._badge:
            bx = rect.right() - 26 if not self._compact else rect.right() - 16
            br = QRectF(bx, rect.center().y() - 9 if not self._compact else rect.top() + 4, 20, 18)
            p.setPen(Qt.NoPen)
            p.setBrush(theme.qcolor("accent"))
            p.drawRoundedRect(br, 9, 9)
            p.setPen(theme.qcolor("button_text"))
            f = QFont(self.font())
            f.setPointSizeF(8)
            f.setBold(True)
            p.setFont(f)
            p.drawText(br, Qt.AlignCenter, str(self._badge if self._badge < 100 else "99+"))
        if self.hasFocus() and self._kbd_focus:
            p.setPen(QPen(theme.qcolor("accent2", 0.7), 1.4))
            p.setBrush(Qt.NoBrush)
            p.drawPath(rounded_path(rect, radius))
        p.end()


class NavIndicator(QWidget):
    """Скользящая подложка активного пункта."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._y = Tween(self, 340, 0.0, lambda _v: self._apply(), easing.IN_OUT)
        self._h = Tween(self, 340, 46.0, lambda _v: self._apply(), easing.IN_OUT)
        self._x = 0
        self._w = 100
        self._ready = False

    def _apply(self):
        self.setGeometry(self._x, int(round(self._y.value)), self._w, int(round(self._h.value)))
        self.update()

    def move_to(self, rect: QRect, animate: bool = True) -> None:
        self._x, self._w = rect.x(), rect.width()
        if animate and self._ready and self.isVisible():
            self._y.to(rect.y())
            self._h.to(rect.height())
        else:
            self._y.jump(rect.y())
            self._h.jump(rect.height())
            self._ready = True
        self._apply()
        self.lower()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        radius = float(theme.radius("button_radius", 13))
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        grad = QLinearGradient(rect.topLeft(), rect.topRight())
        grad.setColorAt(0, theme.qcolor("accent", 0.28))
        grad.setColorAt(1, theme.qcolor("accent2", 0.14))
        p.fillPath(rounded_path(rect, radius), grad)
        p.setPen(QPen(theme.qcolor("accent", 0.45), 1))
        p.drawPath(rounded_path(rect, radius))
        # акцентная полоска слева
        bar = QRectF(rect.left() + 0.5, rect.center().y() - 10, 3.2, 20)
        p.setPen(Qt.NoPen)
        p.setBrush(theme.qcolor("accent2"))
        p.drawRoundedRect(bar, 1.6, 1.6)
        p.end()


class Sidebar(QFrame):
    resized = pyqtSignal()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.resized.emit()
