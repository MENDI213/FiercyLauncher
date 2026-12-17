"""Пользовательская система оформления FiercyLauncher.

Цвета и геометрия хранятся отдельно от QSS, поэтому всё можно менять из UI
без ручного редактирования файлов тем.
"""
from __future__ import annotations

import json
from typing import Any

from PyQt5.QtGui import QColor


PRESETS: dict[str, dict[str, str]] = {
    "dark": {
        "window": "#090D18", "sidebar": "#0D1424", "panel": "#121C30",
        "panel_alt": "#19263D", "input": "#0C1527", "text": "#F4F7FF",
        "muted": "#9BAAC5", "border": "#2B3A56", "accent": "#9B5CFF",
        "accent2": "#27D7E8", "button_text": "#FFFFFF", "danger": "#FF647C",
        "success": "#45D6A0", "selection": "#633AB3",
    },
    "light": {
        "window": "#EDF1F8", "sidebar": "#E3E9F3", "panel": "#FFFFFF",
        "panel_alt": "#F5F7FC", "input": "#FFFFFF", "text": "#182338",
        "muted": "#65748E", "border": "#D0D9E8", "accent": "#7146E8",
        "accent2": "#08AFC3", "button_text": "#FFFFFF", "danger": "#D83D5B",
        "success": "#168C61", "selection": "#CFC1FA",
    },
    "neon": {
        "window": "#080B12", "sidebar": "#101424", "panel": "#171B2D",
        "panel_alt": "#222842", "input": "#0D1220", "text": "#FAF7FF",
        "muted": "#A6A3C2", "border": "#39345F", "accent": "#FF4EDB",
        "accent2": "#35E8FF", "button_text": "#FFFFFF", "danger": "#FF526F",
        "success": "#56F0B5", "selection": "#9C39B5",
    },
    "emerald": {
        "window": "#08130F", "sidebar": "#0D1D17", "panel": "#14281F",
        "panel_alt": "#1E382C", "input": "#0B1A13", "text": "#F0FFF6",
        "muted": "#9AB9A7", "border": "#2D5140", "accent": "#20C982",
        "accent2": "#A3E635", "button_text": "#052116", "danger": "#FB7185",
        "success": "#42D99A", "selection": "#166B4C",
    },
    "crimson": {
        "window": "#13090E", "sidebar": "#1D1018", "panel": "#2A1722",
        "panel_alt": "#3A202D", "input": "#1A0E15", "text": "#FFF4F6",
        "muted": "#C5A5B0", "border": "#593344", "accent": "#F04472",
        "accent2": "#FF9A55", "button_text": "#FFFFFF", "danger": "#FF526F",
        "success": "#46D39B", "selection": "#8D294B",
    },
    "ocean": {
        "window": "#07121B", "sidebar": "#0A1C2B", "panel": "#102638",
        "panel_alt": "#18364D", "input": "#091A28", "text": "#F0FAFF",
        "muted": "#98B7C9", "border": "#28516B", "accent": "#2F9BFF",
        "accent2": "#21D3C5", "button_text": "#FFFFFF", "danger": "#FF647C",
        "success": "#47D9A8", "selection": "#155F91",
    },
}

DEFAULT_GEOMETRY = {
    "window_radius": 22,
    "card_radius": 20,
    "button_radius": 13,
    "control_radius": 11,
    "density": 100,
    "sidebar_width": 236,
    "titlebar_height": 66,
    "shadow_strength": 20,
    "panel_opacity": 88,
    "font_family": "Segoe UI",
    "background_image": "",
    "gradients": True,
    "background_gradient": True,
    "shadows": False,
    "low_effects": True,
}

COLOR_LABELS = {
    "window": "Фон окна",
    "sidebar": "Боковая панель",
    "panel": "Карточки и панели",
    "panel_alt": "Вторичные панели",
    "input": "Поля ввода",
    "text": "Основной текст",
    "muted": "Вторичный текст",
    "border": "Границы и разделители",
    "accent": "Основной акцент",
    "accent2": "Второй акцент градиента",
    "button_text": "Текст кнопок",
    "danger": "Цвет предупреждений",
    "success": "Цвет успеха",
    "selection": "Выделение текста",
}


class AppearanceManager:
    def __init__(self, settings):
        self.settings = settings

    def load(self) -> dict[str, Any]:
        mode = str(self.settings.value("appearance/theme", "dark")).lower()
        if mode not in PRESETS:
            mode = "dark"
        palette = dict(PRESETS[mode])
        raw = self.settings.value("appearance/palette_json", "")
        if raw:
            try:
                stored = json.loads(str(raw))
                if isinstance(stored, dict):
                    for key, value in stored.items():
                        if key in palette and self._valid_color(value):
                            palette[key] = QColor(str(value)).name(QColor.HexArgb) if len(str(value)) == 9 else QColor(str(value)).name()
            except (ValueError, TypeError):
                pass
        geometry = dict(DEFAULT_GEOMETRY)
        for key, default in DEFAULT_GEOMETRY.items():
            value = self.settings.value(f"appearance/{key}", default)
            if isinstance(default, bool):
                if isinstance(value, str):
                    value = value.lower() in ("1", "true", "yes", "on")
                else:
                    value = bool(value)
            elif isinstance(default, int):
                try:
                    value = int(value)
                except (ValueError, TypeError):
                    value = default
            else:
                value = str(value)
            geometry[key] = value
        geometry["window_radius"] = max(0, min(36, geometry["window_radius"]))
        geometry["card_radius"] = max(0, min(32, geometry["card_radius"]))
        geometry["button_radius"] = max(0, min(28, geometry["button_radius"]))
        geometry["control_radius"] = max(0, min(24, geometry["control_radius"]))
        geometry["density"] = max(75, min(130, geometry["density"]))
        geometry["sidebar_width"] = max(190, min(330, geometry["sidebar_width"]))
        geometry["titlebar_height"] = max(48, min(100, geometry["titlebar_height"]))
        geometry["shadow_strength"] = max(0, min(100, geometry["shadow_strength"]))
        geometry["panel_opacity"] = max(35, min(100, geometry["panel_opacity"]))
        return {"mode": mode, "palette": palette, "geometry": geometry}

    def save(self, mode: str, palette: dict[str, str], geometry: dict[str, Any]) -> None:
        mode = mode if mode in PRESETS else "custom"
        self.settings.setValue("appearance/theme", mode)
        self.settings.setValue("appearance/palette_json", json.dumps(palette, ensure_ascii=False))
        for key, value in geometry.items():
            self.settings.setValue(f"appearance/{key}", value)
        self.settings.sync()

    @staticmethod
    def _valid_color(value: Any) -> bool:
        color = QColor(str(value))
        return color.isValid()

    def stylesheet(self, data: dict[str, Any] | None = None) -> str:
        # data позволяет показывать черновое оформление без сохранения в QSettings.
        from styles.qss import build_stylesheet
        return build_stylesheet(data or self.load())
