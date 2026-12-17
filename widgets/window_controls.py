from __future__ import annotations

import math

from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QIcon, QPainter, QPixmap
from PyQt5.QtWidgets import QToolButton, QWidget

from animations import easing
from animations.animator import Tween
from styles import theme_state as theme
from utils.resources import asset
from widgets.helpers import rounded_path
from widgets.icons import icon_pixmap


class WindowControlButton(QToolButton):
    ICONS = {"min": "minus", "max": "square", "close": "x"}

    def __init__(self, kind: str, parent=None):
        super().__init__(parent)
        self.kind = kind
        self._hover = Tween(self, 130, 0.0, lambda _v: self.update())
        self.setFixedSize(38, 34)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        self.setFocusPolicy(Qt.NoFocus)

    def enterEvent(self, e):
        self._hover.to(1.0)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover.to(0.0)
        super().leaveEvent(e)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        h = self._hover.value
        rect = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        path = rounded_path(rect, 10)
        if self.kind == "close":
            p.fillPath(path, theme.qcolor("danger", 0.85 * h))
            color = theme.mix(theme.qcolor("muted"), theme.qcolor("button_text"), h)
        else:
            p.fillPath(path, theme.qcolor("text", 0.09 * h))
            color = theme.mix(theme.qcolor("muted"), theme.qcolor("text"), h)
        size = 14 if self.kind != "max" else 12
        p.drawPixmap(QPointF((self.width() - size) / 2.0, (self.height() - size) / 2.0),
                     icon_pixmap(self.ICONS[self.kind], size, color, 2.2))
        p.end()


class BellButton(QToolButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._count = 0
        self._shake = Tween(self, 700, 1.0, lambda _v: self.update(), easing.LINEAR)
        self._hover = Tween(self, 130, 0.0, lambda _v: self.update())
        self.setFixedSize(40, 36)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        self.setFocusPolicy(Qt.NoFocus)

    def set_count(self, count: int) -> None:
        count = max(0, int(count))
        if count > self._count:
            self._shake.jump(0.0)
            self._shake.to(1.0)
        self._count = count
        self.update()

    def enterEvent(self, e):
        self._hover.to(1.0)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover.to(0.0)
        super().leaveEvent(e)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        h = self._hover.value
        p.fillPath(rounded_path(QRectF(self.rect()).adjusted(2, 2, -2, -2), 11), theme.qcolor("text", 0.09 * h))
        color = theme.mix(theme.qcolor("muted"), theme.qcolor("text"), h)
        s = self._shake.value
        if s < 0.999:
            p.translate(self.width() / 2.0, self.height() / 2.0)
            p.rotate(math.sin(s * math.pi * 6) * 16 * (1.0 - s))
            p.translate(-self.width() / 2.0, -self.height() / 2.0)
        p.drawPixmap(QPointF((self.width() - 20) / 2.0, (self.height() - 20) / 2.0), icon_pixmap("bell", 20, color))
        if self._count:
            r = QRectF(self.width() - 20, 3, 17, 16)
            p.setPen(Qt.NoPen)
            p.setBrush(theme.qcolor("danger"))
            p.drawRoundedRect(r, 8, 8)
            p.setPen(theme.qcolor("button_text"))
            f = p.font()
            f.setPointSizeF(7.5)
            f.setBold(True)
            p.setFont(f)
            p.drawText(r, Qt.AlignCenter, str(self._count if self._count < 10 else "9+"))
        p.end()


class BrandLogo(QWidget):
    def __init__(self, size: int = 34, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self._pix = QPixmap()
        path = asset("icon.ico")
        if path.is_file():
            self._pix = QIcon(str(path)).pixmap(size * 2, size * 2)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        rect = QRectF(self.rect())
        path = rounded_path(rect, rect.width() * 0.28)
        if self._pix.isNull():
            p.fillPath(path, theme.qcolor("accent"))
            p.setPen(theme.qcolor("button_text"))
            p.drawText(rect, Qt.AlignCenter, "F")
        else:
            p.setClipPath(path)
            p.drawPixmap(rect.toRect(), self._pix)
        p.end()
