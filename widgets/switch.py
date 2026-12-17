from __future__ import annotations

from PyQt5.QtCore import QRectF, QSize, Qt
from PyQt5.QtGui import QBrush, QColor, QFontMetrics, QLinearGradient, QPainter, QPen
from PyQt5.QtWidgets import QCheckBox

from animations import easing
from animations.animator import Tween
from styles import theme_state as theme


class SwitchCheckBox(QCheckBox):
    """Тумблер с пружинящим ползунком. Совместим с QCheckBox (toggled/isChecked)."""

    TRACK_W, TRACK_H = 44, 24

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self._pos = Tween(self, 240, 0.0, lambda _v: self.update(), easing.SPRING)
        self._hover = Tween(self, 140, 0.0, lambda _v: self.update())
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        self.toggled.connect(lambda c: self._pos.to(1.0 if c else 0.0))

    def setChecked(self, checked: bool) -> None:
        super().setChecked(checked)
        self._pos.jump(1.0 if checked else 0.0)

    def showEvent(self, e):
        super().showEvent(e)
        self._pos.jump(1.0 if self.isChecked() else 0.0)

    def sizeHint(self) -> QSize:
        fm = QFontMetrics(self.font())
        text_w = fm.horizontalAdvance(self.text()) + 14 if self.text() else 0
        return QSize(self.TRACK_W + text_w + 4, max(self.TRACK_H + 10, fm.height() + 8))

    def minimumSizeHint(self) -> QSize:
        return QSize(self.TRACK_W + 4, self.TRACK_H + 6)

    def hitButton(self, pos) -> bool:
        return self.rect().contains(pos)

    def enterEvent(self, e):
        self._hover.to(1.0)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover.to(0.0)
        super().leaveEvent(e)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        t, h = max(0.0, min(1.0, self._pos.value)), self._hover.value
        track = QRectF(1, (self.height() - self.TRACK_H) / 2.0, self.TRACK_W, self.TRACK_H)
        off = theme.mix(theme.qcolor("panel_alt"), theme.qcolor("border"), 0.7)
        grad = QLinearGradient(track.topLeft(), track.topRight())
        grad.setColorAt(0, theme.mix(off, theme.qcolor("accent"), t))
        grad.setColorAt(1, theme.mix(off, theme.qcolor("accent2"), t))
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(grad))
        p.drawRoundedRect(track, track.height() / 2, track.height() / 2)
        d = track.height() - 8 + 2 * h
        x = track.left() + 4 - h + (track.width() - d - 8 + 2 * h) * t
        p.setBrush(QColor("#FFFFFF") if t > 0.5 else theme.lighten(theme.qcolor("muted"), 0.35))
        p.drawEllipse(QRectF(x, track.center().y() - d / 2.0, d, d))
        if self.hasFocus() and self.focusPolicy() != Qt.NoFocus:
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(theme.qcolor("accent2", 0.8), 1.4))
            p.drawRoundedRect(track.adjusted(-2, -2, 2, 2), track.height() / 2 + 2, track.height() / 2 + 2)
        if self.text():
            p.setPen(theme.qcolor("text") if self.isEnabled() else theme.qcolor("muted"))
            p.setOpacity(1.0 if self.isEnabled() else 0.5)
            p.drawText(QRectF(track.right() + 12, 0, self.width() - track.right() - 12, self.height()),
                       Qt.AlignVCenter | Qt.AlignLeft | Qt.TextWordWrap, self.text())
        p.end()
