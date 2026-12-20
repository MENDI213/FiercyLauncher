"""Кнопки FiercyLauncher: FancyButton, PlayButton, IconButton, Chip."""
from __future__ import annotations

import math
import time

from PyQt5.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PyQt5.QtGui import (QBrush, QColor, QFont, QFontMetrics, QLinearGradient, QPainter, QPen, QPixmap,
                         QRadialGradient)
from PyQt5.QtWidgets import QLabel, QPushButton, QSizePolicy, QToolButton

from animations.animator import Tween
from animations import easing
from styles import theme_state as theme
from widgets.helpers import rounded_path
from widgets.icons import icon_pixmap

_VARIANTS = {"PrimaryButton": "primary", "DangerButton": "danger", "GhostButton": "ghost",
             "ChipButton": "chip", "RamPresetButton": "chip", "SecondaryButton": "secondary"}


class FancyButton(QPushButton):
    """Кнопка с плавным hover/press/focus. Без QSS-рамок — никаких светлых линий сверху."""

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self._icon_name = ""
        self._busy = False
        self._busy_angle = 0.0
        self._hover = Tween(self, 150, 0.0, lambda _v: self.update())
        self._press = Tween(self, 90, 0.0, lambda _v: self.update(), easing.OUT)
        self._focus = Tween(self, 160, 0.0, lambda _v: self.update())
        self._check = Tween(self, 200, 0.0, lambda _v: self.update(), easing.IN_OUT)
        self._ripple = Tween(self, 520, 1.0, lambda _v: self.update(), easing.OUT)
        self._ripple_pos = QPointF()
        self._spin = QTimer(self)
        self._spin.setInterval(32)
        self._spin.timeout.connect(self._tick_spin)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAutoDefault(False)
        self.setAttribute(Qt.WA_Hover, True)
        self.setMinimumHeight(40)
        self.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed)
        self.toggled.connect(lambda checked: self._check.to(1.0 if checked else 0.0))

    # -- API ---------------------------------------------------------------
    def setIconName(self, name: str) -> "FancyButton":
        self._icon_name = name
        self.updateGeometry()
        self.update()
        return self

    def set_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        if busy and theme.animations_enabled():
            self._spin.start()
        else:
            self._spin.stop()
        self.update()

    def _tick_spin(self):
        self._busy_angle = (self._busy_angle + 16) % 360
        self.update()

    def variant(self) -> str:
        return _VARIANTS.get(self.objectName(), "secondary")

    # -- геометрия ---------------------------------------------------------
    def _font_for_paint(self) -> QFont:
        font = QFont(self.font())
        font.setWeight(QFont.DemiBold)
        return font

    def sizeHint(self) -> QSize:
        fm = QFontMetrics(self._font_for_paint())
        width = fm.horizontalAdvance(self.text()) + 36
        if self._icon_name or self._busy:
            width += 24 if self.text() else 0
            if not self.text():
                width = 44
        return QSize(max(width, 96 if self.text() else 40), max(self.minimumHeight(), 40))

    def minimumSizeHint(self) -> QSize:
        return QSize(self.sizeHint().width() if self.text() else 40, self.minimumHeight())

    # -- события -----------------------------------------------------------
    def enterEvent(self, event):
        self._hover.to(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover.to(0.0)
        self._press.to(0.0)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._press.to(1.0)
            if self.isEnabled():
                self._ripple_pos = QPointF(event.pos())
                self._ripple.jump(0.0)
                self._ripple.to(1.0)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        self._press.to(0.0)
        super().mouseReleaseEvent(event)

    def focusInEvent(self, event):
        self._focus.to(1.0 if event.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason) else 0.0)
        super().focusInEvent(event)

    def focusOutEvent(self, event):
        self._focus.to(0.0)
        super().focusOutEvent(event)

    def setChecked(self, checked: bool) -> None:
        super().setChecked(checked)
        self._check.jump(1.0 if checked else 0.0)

    # -- рисование ---------------------------------------------------------
    def paintEvent(self, _event):
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing, True)
            p.setRenderHint(QPainter.TextAntialiasing, True)
            self._paint(p)
        finally:
            p.end()

    def _paint(self, p: QPainter) -> None:
        enabled = self.isEnabled()
        variant = self.variant()
        h, pr, fo, ck = self._hover.value, self._press.value, self._focus.value, self._check.value
        radius = float(theme.radius("button_radius", 13))
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        # Лёгкое «вдавливание» при нажатии.
        if pr > 0:
            rect = rect.adjusted(pr * 0.8, pr * 0.8, -pr * 0.8, -pr * 0.8)
        accent, accent2 = theme.qcolor("accent"), theme.qcolor("accent2")
        text_color = theme.qcolor("text")
        path = rounded_path(rect, radius)
        if not enabled:
            # Приглушаем ВСЮ кнопку (фон + текст) и не рисуем яркий градиент у недоступной «Играть».
            p.setOpacity(0.5)
            if variant == "primary":
                variant = "secondary"

        if variant == "primary" or (variant == "chip" and ck > 0.01):
            grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
            if theme.geometry().get("gradients", True):
                grad.setColorAt(0.0, theme.lighten(accent, 0.10 * h - 0.06 * pr))
                grad.setColorAt(1.0, theme.lighten(accent2, 0.10 * h - 0.06 * pr))
            else:
                flat = theme.lighten(accent, 0.10 * h - 0.06 * pr)
                grad.setColorAt(0.0, flat)
                grad.setColorAt(1.0, flat)
            if variant == "chip":
                a = ck
                c0, c1 = theme.qcolor("accent", 0.9 * a), theme.qcolor("accent2", 0.9 * a)
                base = theme.mix(theme.qcolor("panel_alt"), theme.qcolor("panel_alt"), 0)
                p.fillPath(path, base)
                grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
                grad.setColorAt(0, c0)
                grad.setColorAt(1, c1)
            p.fillPath(path, QBrush(grad))
            text_color = theme.qcolor("button_text")
        elif variant == "danger":
            danger = theme.qcolor("danger")
            p.fillPath(path, theme.qcolor("danger", 0.12 + 0.20 * h + 0.10 * pr))
            p.setPen(QPen(theme.qcolor("danger", 0.35 + 0.35 * h), 1.0))
            p.drawPath(path)
            text_color = theme.lighten(danger, 0.18)
        elif variant == "ghost":
            p.fillPath(path, theme.qcolor("text", 0.06 * h + 0.05 * pr))
            text_color = theme.mix(theme.qcolor("muted"), theme.qcolor("text"), h)
        else:  # secondary / chip (выкл.)
            fill = theme.mix(theme.qcolor("panel_alt"), theme.lighten(theme.qcolor("panel_alt"), 0.10), h)
            p.fillPath(path, fill)
            border = theme.mix(theme.qcolor("border"), accent, 0.55 * h)
            p.setPen(QPen(border, 1.0))
            p.drawPath(path)
        rp = self._ripple.value
        if rp < 0.999 and enabled:
            p.save()
            p.setClipPath(path)
            radius_r = (max(self.width(), self.height()) * 1.15) * rp
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, int(70 * (1.0 - rp))))
            p.drawEllipse(self._ripple_pos, radius_r, radius_r)
            p.restore()
        if fo > 0.01:
            p.setPen(QPen(theme.qcolor("accent2", 0.85 * fo), 1.6))
            p.setBrush(Qt.NoBrush)
            p.drawPath(rounded_path(QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5), radius))
        font = self._font_for_paint()
        p.setFont(font)
        fm = QFontMetrics(font)
        icon_size = 18
        has_icon = bool(self._icon_name) or self._busy
        text = fm.elidedText(self.text(), Qt.ElideRight, max(0, self.width() - 28 - (icon_size + 8 if has_icon else 0)))
        text_w = fm.horizontalAdvance(text)
        total = text_w + ((icon_size + (8 if text else 0)) if has_icon else 0)
        x = (self.width() - total) / 2.0
        cy = self.height() / 2.0
        if has_icon:
            ir = QRectF(x, cy - icon_size / 2.0, icon_size, icon_size)
            if self._busy:
                p.setPen(QPen(text_color, 2.0, Qt.SolidLine, Qt.RoundCap))
                p.drawArc(ir.adjusted(2, 2, -2, -2), int(-self._busy_angle * 16), 100 * 16)
            else:
                p.drawPixmap(ir.topLeft(), icon_pixmap(self._icon_name, icon_size, text_color, 2.0))
            x += icon_size + (8 if text else 0)
        p.setPen(text_color)
        p.drawText(QRectF(x, 0, text_w + 2, self.height()), Qt.AlignVCenter | Qt.AlignLeft, text)


class PlayButton(FancyButton):
    """Главная кнопка запуска: крупная, с мягким дышащим свечением."""

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self.setObjectName("PrimaryButton")
        self.setMinimumHeight(60)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._t0 = time.monotonic()
        self._glow = QTimer(self)
        self._glow.setInterval(50)
        self._glow_pix = QPixmap()
        self._glow_key = None
        self._glow.timeout.connect(self.update)

    def sizeHint(self) -> QSize:
        return QSize(260, 60)

    def _font_for_paint(self) -> QFont:
        font = QFont(self.font())
        font.setPointSizeF(max(11.5, font.pointSizeF() + 2.0))
        font.setWeight(QFont.Bold)
        font.setLetterSpacing(QFont.AbsoluteSpacing, 1.4)
        return font

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_glow()

    def hideEvent(self, event):
        self._glow.stop()
        super().hideEvent(event)

    def changeEvent(self, event):
        super().changeEvent(event)
        self._sync_glow()

    def _sync_glow(self):
        if self.isVisible() and self.isEnabled() and theme.animations_enabled():
            if not self._glow.isActive():
                self._glow.start()
        else:
            self._glow.stop()

    def _paint(self, p: QPainter) -> None:
        if self.isEnabled() and self._glow.isActive():
            t = time.monotonic() - self._t0
            pulse = 0.5 + 0.5 * math.sin(t * 2.0)
            key = (self.width(), self.height(), theme.qcolor("accent").name())
            if key != self._glow_key:
                self._glow_key = key
                self._glow_pix = QPixmap(self.size())
                self._glow_pix.fill(Qt.transparent)
                q = QPainter(self._glow_pix)
                glow = QRadialGradient(QRectF(self.rect()).center(), self.width() * 0.55)
                glow.setColorAt(0.0, theme.qcolor("accent", 0.20))
                glow.setColorAt(1.0, theme.qcolor("accent", 0.0))
                q.fillRect(self.rect(), QBrush(glow))
                q.end()
            p.setOpacity(0.35 + 0.65 * pulse)
            p.drawPixmap(0, 0, self._glow_pix)
            p.setOpacity(1.0)
        super()._paint(p)


class IconButton(QToolButton):
    """Квадратная кнопка-иконка (обновить, закрыть, меню)."""

    def __init__(self, icon_name: str, size: int = 40, tooltip: str = "", parent=None):
        super().__init__(parent)
        self._name = icon_name
        self._hover = Tween(self, 140, 0.0, lambda _v: self.update())
        self.setFixedSize(size, size)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        self.setFocusPolicy(Qt.StrongFocus)
        if tooltip:
            self.setToolTip(tooltip)

    def setIconName(self, name: str):
        self._name = name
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
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = float(theme.radius("button_radius", 13))
        path = rounded_path(rect, radius)
        p.fillPath(path, theme.mix(theme.qcolor("panel_alt"), theme.lighten(theme.qcolor("panel_alt"), 0.12), h))
        p.setPen(QPen(theme.mix(theme.qcolor("border"), theme.qcolor("accent"), 0.5 * h), 1))
        p.drawPath(path)
        if not self.isEnabled():
            p.setOpacity(0.4)
        color = theme.mix(theme.qcolor("muted"), theme.qcolor("text"), h)
        s = int(self.width() * 0.46)
        p.drawPixmap(QPointF((self.width() - s) / 2.0, (self.height() - s) / 2.0),
                     icon_pixmap(self._name, s, color, 2.0))
        p.end()


class Chip(QLabel):
    """Небольшая «таблетка»: версия, загрузчик, статус. tone: neutral|accent|success|warning|danger."""

    def __init__(self, text: str = "", tone: str = "neutral", icon: str = "", parent=None):
        super().__init__(text, parent)
        self.setObjectName("Chip")
        self.setProperty("tone", tone)
        self.setAlignment(Qt.AlignCenter)
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)

    def set_tone(self, tone: str) -> None:
        self.setProperty("tone", tone)
        self.style().unpolish(self)
        self.style().polish(self)
