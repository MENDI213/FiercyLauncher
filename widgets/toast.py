"""Всплывающие уведомления: выезжают справа, с индикатором оставшегося времени."""
from __future__ import annotations

from PyQt5.QtCore import QPoint, QPropertyAnimation, QRectF, Qt, QTimer, QByteArray, QVariantAnimation
from PyQt5.QtGui import QPainter
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QLabel, QToolButton, QVBoxLayout

from animations import easing
from animations.animator import motion_enabled
from styles import theme_state as theme
from widgets.icons import icon_pixmap

_ICON = {"info": ("info", "accent2"), "success": ("check", "success"),
         "warning": ("alert", "danger"), "error": ("alert", "danger")}


class ToastNotification(QFrame):
    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("ToastCard")
        self.setFixedWidth(360)
        self.setAttribute(Qt.WA_StyledBackground, True)
        row = QHBoxLayout(self)
        row.setContentsMargins(14, 12, 10, 14)
        row.setSpacing(12)
        self.icon = QLabel()
        self.icon.setObjectName("ToastIcon")
        self.icon.setFixedSize(34, 34)
        self.icon.setAlignment(Qt.AlignCenter)
        row.addWidget(self.icon, 0, Qt.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(2)
        self.title = QLabel()
        self.title.setObjectName("ToastTitle")
        self.title.setWordWrap(True)
        self.message = QLabel()
        self.message.setObjectName("ToastMessage")
        self.message.setWordWrap(True)
        col.addWidget(self.title)
        col.addWidget(self.message)
        row.addLayout(col, 1)
        self.close_button = QToolButton()
        self.close_button.setObjectName("ToastClose")
        self.close_button.setFixedSize(24, 24)
        self.close_button.setCursor(Qt.PointingHandCursor)
        self.close_button.setIcon(__import__("PyQt5.QtGui", fromlist=["QIcon"]).QIcon(icon_pixmap("x", 12, theme.qcolor("muted"))))
        self.close_button.clicked.connect(self.hide_animated)
        row.addWidget(self.close_button, 0, Qt.AlignTop)
        self._kind = "info"
        self._remaining = 0.0
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide_animated)
        self._countdown = QVariantAnimation(self)
        self._countdown.valueChanged.connect(self._on_count)
        self._slide = None
        self.hide()

    def _on_count(self, value):
        self._remaining = float(value)
        self.update()

    def show_message(self, title: str, message: str, kind: str = "info", duration: int = 4300) -> None:
        kind = kind if kind in _ICON else "info"
        self._kind = kind
        self.setProperty("kind", kind)
        self.style().unpolish(self)
        self.style().polish(self)
        name, color = _ICON[kind]
        self.icon.setPixmap(icon_pixmap(name, 20, theme.qcolor(color)))
        self.title.setText(title)
        self.message.setText(message)
        self.message.setVisible(bool(message))
        self.adjustSize()
        self._timer.stop()
        self._countdown.stop()
        self._countdown.setDuration(max(1200, int(duration)))
        self._countdown.setStartValue(1.0)
        self._countdown.setEndValue(0.0)
        self.show()
        self.raise_()
        target = self._target_pos()
        if motion_enabled():
            if self._slide is not None:
                self._slide.stop()
            self.move(target + QPoint(60, 0))
            self._slide = QPropertyAnimation(self, QByteArray(b"pos"), self)
            self._slide.setDuration(380)
            self._slide.setEasingCurve(easing.OUT)
            self._slide.setEndValue(target)
            self._slide.start()
        else:
            self.move(target)
        self._countdown.start()
        self._timer.start(max(1200, int(duration)))

    def _target_pos(self) -> QPoint:
        parent = self.parentWidget()
        self.adjustSize()
        return QPoint(parent.width() - self.width() - 28, parent.height() - self.height() - 28)

    def reposition(self) -> None:
        if self.isVisible():
            self.move(self._target_pos())

    def hide_animated(self) -> None:
        self._timer.stop()
        self._countdown.stop()
        if not self.isVisible():
            return
        if not motion_enabled():
            self.hide()
            return
        anim = QPropertyAnimation(self, QByteArray(b"pos"), self)
        anim.setDuration(240)
        anim.setEasingCurve(easing.IN)
        anim.setEndValue(self.pos() + QPoint(self.width() + 40, 0))
        anim.finished.connect(self.hide)
        anim.start(QPropertyAnimation.DeleteWhenStopped)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._remaining > 0.001:
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing, True)
            color = {"success": "success", "warning": "danger", "error": "danger"}.get(self._kind, "accent2")
            p.setPen(Qt.NoPen)
            p.setBrush(theme.qcolor(color, 0.85))
            w = (self.width() - 28) * self._remaining
            p.drawRoundedRect(QRectF(14, self.height() - 7, max(2.0, w), 3), 1.5, 1.5)
            p.end()
