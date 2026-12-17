"""Общее состояние палитры для самописных виджетов FiercyLauncher.

AppearanceManager.stylesheet() обновляет его при каждом применении темы,
поэтому кнопки, меню и прогресс-бары всегда рисуются актуальными цветами.
"""
from __future__ import annotations

from PyQt5.QtGui import QColor

_PALETTE: dict[str, str] = {
    "window": "#0A0B12", "sidebar": "#0E1019", "panel": "#131522",
    "panel_alt": "#1B1E30", "input": "#0F1119", "text": "#F4F5FB",
    "muted": "#8D92AB", "border": "#262A40", "accent": "#7C5CFF",
    "accent2": "#22D3EE", "button_text": "#FFFFFF", "danger": "#FF5C77",
    "success": "#3DDC97", "selection": "#4B3BB0",
}
_GEOMETRY: dict = {"button_radius": 14, "control_radius": 12, "low_effects": False}


def set_theme(palette: dict, geometry: dict) -> None:
    _PALETTE.update({k: str(v) for k, v in palette.items()})
    _GEOMETRY.update(geometry)


def qcolor(key: str, alpha: float = 1.0) -> QColor:
    color = QColor(str(_PALETTE.get(key, "#FFFFFF")))
    if not color.isValid():
        color = QColor("#FFFFFF")
    if alpha < 1.0:
        color.setAlphaF(max(0.0, min(1.0, alpha)))
    return color


def mix(a: QColor, b: QColor, t: float) -> QColor:
    t = max(0.0, min(1.0, float(t)))
    return QColor(
        int(round(a.red() + (b.red() - a.red()) * t)),
        int(round(a.green() + (b.green() - a.green()) * t)),
        int(round(a.blue() + (b.blue() - a.blue()) * t)),
        int(round(a.alpha() + (b.alpha() - a.alpha()) * t)),
    )


def lighten(color: QColor, amount: float) -> QColor:
    """amount > 0 — посветлить, amount < 0 — затемнить."""
    if amount >= 0:
        return mix(color, QColor(255, 255, 255, color.alpha()), amount)
    return mix(color, QColor(0, 0, 0, color.alpha()), -amount)


def radius(key: str, default: int = 14) -> int:
    try:
        return int(_GEOMETRY.get(key, default))
    except (TypeError, ValueError):
        return default


def animations_enabled() -> bool:
    return not bool(_GEOMETRY.get("low_effects", False))


def palette() -> dict:
    return dict(_PALETTE)


def geometry() -> dict:
    return dict(_GEOMETRY)
