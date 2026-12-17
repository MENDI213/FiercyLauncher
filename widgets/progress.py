from __future__ import annotations

import time

from PyQt5.QtCore import QRectF, Qt, QTimer
from PyQt5.QtGui import QBrush, QLinearGradient, QPainter
from PyQt5.QtWidgets import QProgressBar

from animations import easing
from animations.animator import Tween
from styles import theme_state as theme


class GlowProgressBar(QProgressBar):
    """Скруглённый прогресс-бар: плавное значение, блик по заполнению, режим «неопределённо» (range 0..0)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setTextVisible(False)
        self.setFixedHeight(10)
        self._shown = Tween(self, 320, 0.0, lambda _v: self.update(), easing.OUT)
        self._t0 = time.monotonic()
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self.update)

    def _fraction(self) -> float:
        span = self.maximum() - self.minimum()
        if span <= 0:
            return 0.0
        return max(0.0, min(1.0, (self.value() - self.minimum()) / span))

    def _sync(self):
        self._shown.to(self._fraction())
        if self.isVisible() and theme.animations_enabled() and (self.maximum() == self.minimum() or self.value() > self.minimum()):
            self._timer.start()
        elif self.maximum() != self.minimum():
            self._timer.stop()

    def setValue(self, value: int) -> None:
        super().setValue(value)
        self._sync()

    def setRange(self, minimum: int, maximum: int) -> None:
        super().setRange(minimum, maximum)
        self._sync()

    def reset(self) -> None:
        super().reset()
        self._shown.jump(0.0)

    def showEvent(self, e):
        super().showEvent(e)
        self._shown.jump(self._fraction())
        self._sync()

    def hideEvent(self, e):
        self._timer.stop()
        super().hideEvent(e)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect())
        r = rect.height() / 2.0
        p.setPen(Qt.NoPen)
        p.setBrush(theme.mix(theme.qcolor("input"), theme.qcolor("border"), 0.55))
        p.drawRoundedRect(rect, r, r)
        indeterminate = self.maximum() == self.minimum()
        t = time.monotonic() - self._t0
        if indeterminate:
            w = rect.width() * 0.34
            x = (t * 0.9 % 1.4) * (rect.width() + w) - w
            fill = QRectF(max(rect.left(), x), rect.top(), 0, rect.height())
            fill.setRight(min(rect.right(), x + w))
            if fill.width() <= 1:
                p.end()
                return
        else:
            f = max(0.0, min(1.0, self._shown.value))
            if f <= 0.002:
                p.end()
                return
            fill = QRectF(rect.left(), rect.top(), max(rect.height(), rect.width() * f), rect.height())
        grad = QLinearGradient(fill.topLeft(), fill.topRight())
        grad.setColorAt(0, theme.qcolor("accent"))
        grad.setColorAt(1, theme.qcolor("accent2"))
        p.setBrush(QBrush(grad))
        p.drawRoundedRect(fill, r, r)
        if theme.animations_enabled() and not indeterminate:
            sheen_x = fill.left() + ((t * 0.6) % 1.6 - 0.3) * fill.width()
            sheen = QLinearGradient(sheen_x - 30, 0, sheen_x + 30, 0)
            sheen.setColorAt(0, theme.qcolor("text", 0.0))
            sheen.setColorAt(0.5, theme.qcolor("text", 0.22))
            sheen.setColorAt(1, theme.qcolor("text", 0.0))
            p.setClipRect(fill)
            p.setBrush(QBrush(sheen))
            p.drawRoundedRect(fill, r, r)
        p.end()
