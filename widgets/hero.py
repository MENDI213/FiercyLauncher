from __future__ import annotations

import math
import time

from PyQt5.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt5.QtGui import QBrush, QIcon, QLinearGradient, QPainter, QPen, QPixmap, QRadialGradient
from PyQt5.QtWidgets import QFrame, QWidget

from styles import theme_state as theme
from utils.resources import asset
from widgets.helpers import rounded_path


class HeroBanner(QFrame):
    """Баннер с дрейфующими цветовыми пятнами. Фон и пятна рисуются из кэша, кадр ≈ 3 drawPixmap."""

    FPS = 24

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("HeroBanner")
        self._t0 = time.monotonic()
        self._bg = QPixmap()
        self._bg_key = None
        self._orbs: dict[str, QPixmap] = {}
        self._timer = QTimer(self)
        self._timer.setInterval(1000 // self.FPS)
        self._timer.timeout.connect(self.update)

    def showEvent(self, e):
        super().showEvent(e)
        if theme.animations_enabled():
            self._timer.start()

    def hideEvent(self, e):
        self._timer.stop()
        super().hideEvent(e)

    def _build_cache(self) -> None:
        key = (self.width(), self.height(), str(theme.palette()), theme.radius("card_radius", 20))
        if key == self._bg_key:
            return
        self._bg_key = key
        dpr = 1.0
        w, h = self.width(), self.height()
        rect = QRectF(0.5, 0.5, w - 1, h - 1)
        pix = QPixmap(int(w * dpr), int(h * dpr))
        pix.fill(Qt.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.Antialiasing, True)
        path = rounded_path(rect, float(theme.radius("card_radius", 20)) + 4)
        base = QLinearGradient(rect.topLeft(), rect.bottomRight())
        base.setColorAt(0, theme.mix(theme.qcolor("panel_alt"), theme.qcolor("accent"), 0.22))
        base.setColorAt(0.55, theme.qcolor("panel"))
        base.setColorAt(1, theme.mix(theme.qcolor("panel"), theme.qcolor("accent2"), 0.16))
        p.fillPath(path, base)
        p.setPen(QPen(theme.qcolor("border"), 1))
        p.drawPath(path)
        p.end()
        self._bg = pix
        self._orbs.clear()
        size = int(max(w, 400) * 1.1)
        for name in ("accent", "accent2"):
            orb = QPixmap(size, size)
            orb.fill(Qt.transparent)
            q = QPainter(orb)
            rg = QRadialGradient(QPointF(size / 2, size / 2), size / 2)
            rg.setColorAt(0, theme.qcolor(name, 0.30))
            rg.setColorAt(1, theme.qcolor(name, 0.0))
            q.fillRect(orb.rect(), QBrush(rg))
            q.end()
            self._orbs[name] = orb

    def paintEvent(self, _e):
        self._build_cache()
        p = QPainter(self)
        p.drawPixmap(0, 0, self._bg)
        rect = QRectF(self.rect())
        p.setClipPath(rounded_path(rect.adjusted(0.5, 0.5, -0.5, -0.5), float(theme.radius("card_radius", 20)) + 4))
        t = (time.monotonic() - self._t0) if self._timer.isActive() else 0.0
        for i, (key, fx, fy, sp) in enumerate((("accent", 0.82, 0.18, 0.35), ("accent2", 0.15, 0.95, 0.28))):
            orb = self._orbs[key]
            cx = rect.width() * (fx + 0.06 * math.sin(t * sp + i))
            cy = rect.height() * (fy + 0.10 * math.cos(t * sp * 1.2 + i * 2))
            p.drawPixmap(int(cx - orb.width() / 2), int(cy - orb.height() / 2), orb)
        p.end()


class FloatingEmblem(QWidget):
    def __init__(self, size: int = 104, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size + 14)
        self._logo = size
        self._t0 = time.monotonic()
        self._pix = QPixmap()
        path = asset("icon.ico")
        if path.is_file():
            self._pix = QIcon(str(path)).pixmap(size * 2, size * 2)
        self._timer = QTimer(self)
        self._timer.setInterval(42)
        self._timer.timeout.connect(self.update)
        self._glow_pix = QPixmap()
        self._glow_key = None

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
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        t = (time.monotonic() - self._t0) if self._timer.isActive() else 0.0
        dy = 6.0 + 5.0 * math.sin(t * 1.3)
        s = float(self._logo)
        rect = QRectF((self.width() - s) / 2.0, dy, s, s)
        key = (self.width(), self.height(), theme.qcolor("accent").name())
        if key != self._glow_key:
            self._glow_key = key
            self._glow_pix = QPixmap(self.size())
            self._glow_pix.fill(Qt.transparent)
            q = QPainter(self._glow_pix)
            g = QRadialGradient(QRectF(self.rect()).center(), min(self.width(), self.height()) * 0.5)
            g.setColorAt(0, theme.qcolor("accent", 0.40))
            g.setColorAt(1, theme.qcolor("accent", 0.0))
            q.fillRect(self.rect(), QBrush(g))
            q.end()
        p.drawPixmap(0, 0, self._glow_pix)
        path = rounded_path(rect, s * 0.26)
        if self._pix.isNull():
            p.fillPath(path, theme.qcolor("accent"))
        else:
            p.setClipPath(path)
            p.drawPixmap(rect.toRect(), self._pix)
            p.setClipping(False)
        p.setPen(QPen(theme.qcolor("text", 0.22), 1.2))
        p.drawPath(path)
        p.end()
