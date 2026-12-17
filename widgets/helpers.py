from __future__ import annotations

from PyQt5.QtCore import QRectF
from PyQt5.QtGui import QPainterPath


def rounded_path(rect: QRectF, radius: float) -> QPainterPath:
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    return path
