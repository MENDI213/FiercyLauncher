"""Базовые примитивы анимации: Tween, fade, slide, stagger.

Все анимации уважают режим «слабый ПК» (styles.theme_state.animations_enabled)
и системную настройку: при отключённых эффектах значения применяются мгновенно.
"""
from __future__ import annotations

from typing import Callable, Iterable

from PyQt5.QtCore import (QAbstractAnimation, QByteArray, QObject, QPoint, QPropertyAnimation,
                          QTimer, QVariantAnimation)
from PyQt5.QtWidgets import QGraphicsOpacityEffect, QWidget

from animations import easing
from styles import theme_state
from styles.tokens import DUR_BASE, DUR_FAST


def motion_enabled() -> bool:
    return theme_state.animations_enabled()


class Tween(QObject):
    """Плавное число 0..1 (или любое float) с колбэком на каждый кадр.

    tween.to(1.0) — анимирует от текущего значения; jump() — без анимации.
    """

    def __init__(self, owner: QObject, duration: int = DUR_FAST, start: float = 0.0,
                 callback: Callable[[float], None] | None = None, curve=None):
        super().__init__(owner)
        self.value = float(start)
        self._callback = callback
        self._duration = duration
        self._anim = QVariantAnimation(self)
        self._anim.setEasingCurve(curve or easing.OUT)
        self._anim.valueChanged.connect(self._on_value)

    def _on_value(self, value) -> None:
        self.value = float(value)
        if self._callback is not None:
            self._callback(self.value)

    def to(self, target: float, duration: int | None = None, curve=None) -> None:
        target = float(target)
        if not motion_enabled():
            self.jump(target)
            return
        self._anim.stop()
        if abs(target - self.value) < 1e-4:
            self.jump(target)
            return
        # Не наследуем кривую от предыдущего запуска Tween.
        self._anim.setEasingCurve(curve or easing.OUT)
        self._anim.setDuration(max(1, int(duration if duration is not None else self._duration)))
        self._anim.setStartValue(self.value)
        self._anim.setEndValue(target)
        self._anim.start()

    def jump(self, target: float) -> None:
        self._anim.stop()
        self._on_value(target)

    @property
    def running(self) -> bool:
        return self._anim.state() == QAbstractAnimation.Running


def animate_property(target: QObject, prop: str, end, duration: int = DUR_BASE, curve=None,
                     start=None, finished: Callable[[], None] | None = None) -> QPropertyAnimation | None:
    """QPropertyAnimation одной строкой. Возвращает анимацию (или None без анимаций)."""
    if not motion_enabled():
        target.setProperty(prop, end)
        if finished:
            finished()
        return None
    anim = QPropertyAnimation(target, QByteArray(prop.encode()), target)
    anim.setDuration(duration)
    anim.setEasingCurve(curve or easing.OUT)
    if start is not None:
        anim.setStartValue(start)
    anim.setEndValue(end)
    if finished:
        anim.finished.connect(finished)
    anim.start(QAbstractAnimation.DeleteWhenStopped)
    return anim


def _opacity_effect(widget: QWidget) -> QGraphicsOpacityEffect | None:
    """Возвращает opacity-effect, не уничтожая уже установленный чужой эффект."""
    current = widget.graphicsEffect()
    if isinstance(current, QGraphicsOpacityEffect):
        return current
    if current is not None:
        return None
    effect = QGraphicsOpacityEffect()
    widget.setGraphicsEffect(effect)
    widget._fiercy_owned_opacity_effect = effect
    return effect


def fade_in(widget: QWidget, duration: int = DUR_BASE, delay: int = 0) -> None:
    """Безопасное появление через opacity без замены чужих graphics effects."""
    if widget is None or not motion_enabled():
        return

    def start_fade() -> None:
        try:
            current_effect = widget.graphicsEffect()
        except RuntimeError:
            return

        # В Qt у виджета может быть только один graphics effect. Не ломаем
        # пользовательский эффект тени/размытия ради декоративного fade.
        if current_effect is not None and not isinstance(current_effect, QGraphicsOpacityEffect):
            return

        owned = False
        if current_effect is None:
            effect = QGraphicsOpacityEffect()
            widget.setGraphicsEffect(effect)
            widget._fiercy_owned_opacity_effect = effect
            owned = True
            start_value = 0.0
        else:
            effect = current_effect
            owned = getattr(widget, "_fiercy_owned_opacity_effect", None) is effect
            start_value = float(effect.opacity())

        previous = getattr(widget, "_fiercy_opacity_animation", None)
        if previous is not None:
            previous.stop()

        anim = QPropertyAnimation(effect, QByteArray(b"opacity"), widget)
        anim.setDuration(max(1, int(duration)))
        anim.setStartValue(start_value)
        anim.setEndValue(1.0)
        anim.setEasingCurve(easing.OUT)

        def done() -> None:
            try:
                if getattr(widget, "_fiercy_opacity_animation", None) is not anim:
                    return
                widget._fiercy_opacity_animation = None
                if widget.graphicsEffect() is effect:
                    if owned and getattr(widget, "_fiercy_owned_opacity_effect", None) is effect:
                        widget.setGraphicsEffect(None)
                        widget._fiercy_owned_opacity_effect = None
                    else:
                        effect.setOpacity(1.0)
            except RuntimeError:
                return

        anim.finished.connect(done)
        widget._fiercy_opacity_animation = anim
        anim.start(QAbstractAnimation.DeleteWhenStopped)

    if delay > 0:
        QTimer.singleShot(max(0, int(delay)), start_fade)
    else:
        start_fade()


def fade_out(widget: QWidget, duration: int = DUR_FAST, finished: Callable[[], None] | None = None) -> None:
    if not motion_enabled():
        if finished:
            finished()
        return
    effect = _opacity_effect(widget)
    if effect is None:
        if finished:
            finished()
        return
    anim = QPropertyAnimation(effect, QByteArray(b"opacity"), widget)
    anim.setDuration(duration)
    anim.setStartValue(1.0)
    anim.setEndValue(0.0)
    anim.setEasingCurve(easing.IN)

    def done():
        try:
            if widget.graphicsEffect() is effect and getattr(widget, "_fiercy_owned_opacity_effect", None) is effect:
                # Оставляем нулевую opacity до того, как callback скроет/удалит виджет.
                effect.setOpacity(0.0)
            if finished:
                finished()
        except RuntimeError:
            return

    anim.finished.connect(done)
    anim.start(QAbstractAnimation.DeleteWhenStopped)


def slide_fade_in(widget: QWidget, dy: int = 14, duration: int = DUR_BASE + 60, delay: int = 0) -> None:
    """Появление со сдвигом снизу. Для виджетов вне layout-а двигается pos, иначе только fade."""
    fade_in(widget, duration, delay)
    if widget.parentWidget() is None or widget.parentWidget().layout() is not None:
        return
    end = QPoint(widget.pos())
    widget.move(end.x(), end.y() + dy)
    QTimer.singleShot(max(0, delay), lambda: animate_property(widget, "pos", end, duration, easing.OUT))


def stagger_in(widgets: Iterable[QWidget], step: int = 38, duration: int = DUR_BASE + 40,
               limit: int = 10) -> None:
    """Каскадное появление группы карточек (ограничено, чтобы не нагружать GPU)."""
    for index, widget in enumerate(list(widgets)[:limit]):
        fade_in(widget, duration, delay=index * step)
