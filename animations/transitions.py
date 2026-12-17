"""Надёжные переходы между страницами через один затухающий снимок.

Сначала мгновенно переключается QStackedWidget, затем поверх новой страницы
плавно исчезает снимок предыдущего состояния. При быстрых повторных кликах
снимается именно текущая композиция (включая незавершённый переход), поэтому
старые страницы не накапливаются и не накладываются друг на друга.
"""
from __future__ import annotations

from PyQt5.QtCore import QRectF, QSize, Qt, QVariantAnimation
from PyQt5.QtGui import QPainter, QPixmap
from PyQt5.QtWidgets import QGraphicsBlurEffect, QStackedWidget, QWidget

from animations import easing
from animations.animator import motion_enabled
from styles.tokens import DUR_PAGE


class _TransitionOverlay(QWidget):
    """Неперехватывающий ввод слой со снимком предыдущего экрана."""

    def __init__(self, stack: "TransitionStack"):
        super().__init__(stack)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._pixmap = QPixmap()
        self._progress = 1.0

        # Размываем только уходящий снимок, а не реальные страницы/их эффекты.
        self._blur = QGraphicsBlurEffect(self)
        self._blur.setBlurRadius(0.0)
        self._blur.setBlurHints(QGraphicsBlurEffect.PerformanceHint)
        self.setGraphicsEffect(self._blur)

        self._animation = QVariantAnimation(self)
        self._animation.setDuration(max(140, int(DUR_PAGE)))
        self._animation.setStartValue(0.0)
        self._animation.setEndValue(1.0)
        self._animation.setEasingCurve(easing.OUT)
        self._animation.valueChanged.connect(self._set_progress)
        self._animation.finished.connect(self.clear)
        self.hide()

    @property
    def running(self) -> bool:
        from PyQt5.QtCore import QAbstractAnimation
        return self._animation.state() == QAbstractAnimation.Running

    def play(self, pixmap: QPixmap) -> None:
        self._animation.stop()
        self._pixmap = pixmap
        self._progress = 0.0
        self._blur.setBlurRadius(0.0)
        self.setGeometry(self.parentWidget().rect())
        self.show()
        self.raise_()
        self.update()
        self._animation.start()

    def _set_progress(self, value) -> None:
        self._progress = max(0.0, min(1.0, float(value)))
        # Лёгкое размытие в конце усиливает ощущение плавного перехода,
        # не превращая весь интерфейс в тяжёлый blur-эффект.
        self._blur.setBlurRadius(9.0 * self._progress)
        self.update()

    def clear(self) -> None:
        self._animation.stop()
        self.hide()
        self._pixmap = QPixmap()
        self._progress = 1.0
        self._blur.setBlurRadius(0.0)

    def paintEvent(self, _event) -> None:
        if self._pixmap.isNull():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        painter.setOpacity(1.0 - self._progress)
        painter.drawPixmap(QRectF(self.rect()), self._pixmap, QRectF(self._pixmap.rect()))
        painter.end()


class TransitionStack(QStackedWidget):
    """QStackedWidget с атомарным переключением и безопасным blur/fade."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._overlay = _TransitionOverlay(self)

    def setCurrentIndex(self, index: int) -> None:
        # Сохраняем стандартную семантику Qt для индексов вне диапазона.
        if index < 0 or index >= self.count():
            self._overlay.clear()
            super().setCurrentIndex(index)
            return

        if index == self.currentIndex():
            return

        if (not motion_enabled() or not self.isVisible() or self.width() < 40
                or self.height() < 40 or self.currentWidget() is None):
            self._overlay.clear()
            super().setCurrentIndex(index)
            return

        # Важно: grab() делается ДО остановки старого оверлея. При быстром
        # переключении он захватывает текущий видимый кадр целиком, а не только
        # прозрачный дочерний overlay и не устаревшую страницу.
        previous_frame = self.grab()
        self._overlay.clear()
        super().setCurrentIndex(index)

        if previous_frame.isNull():
            return
        self._overlay.play(previous_frame)

    def setCurrentWidget(self, widget: QWidget) -> None:
        index = self.indexOf(widget)
        if index >= 0:
            self.setCurrentIndex(index)

    def minimumSizeHint(self) -> QSize:
        current = self.currentWidget()
        return current.minimumSizeHint() if current is not None else QSize(0, 0)

    def sizeHint(self) -> QSize:
        current = self.currentWidget()
        return current.sizeHint() if current is not None else QSize(0, 0)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        overlay = getattr(self, "_overlay", None)
        if overlay is not None:
            overlay.setGeometry(self.rect())
