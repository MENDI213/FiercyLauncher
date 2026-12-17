"""Единая библиотека кривых плавности. Остальной код не создаёт QEasingCurve сам."""
from __future__ import annotations

from PyQt5.QtCore import QEasingCurve, QPointF


def bezier(x1: float, y1: float, x2: float, y2: float) -> QEasingCurve:
    curve = QEasingCurve(QEasingCurve.BezierSpline)
    curve.addCubicBezierSegment(QPointF(x1, y1), QPointF(x2, y2), QPointF(1.0, 1.0))
    return curve


# Быстрый старт, мягкая остановка — для появления и наведения.
OUT = bezier(0.16, 1.0, 0.30, 1.0)
# Симметричная — для перемещения индикаторов и изменения размеров.
IN_OUT = bezier(0.65, 0.0, 0.35, 1.0)
# Медленный старт — для исчезновения.
IN = bezier(0.50, 0.0, 0.85, 0.30)
# Лёгкий «пружинящий» выброс — для переключателей и нажатий.
SPRING = bezier(0.34, 1.45, 0.64, 1.0)
LINEAR = QEasingCurve(QEasingCurve.Linear)
