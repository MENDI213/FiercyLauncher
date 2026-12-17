"""Дизайн-токены FiercyLauncher: шкала отступов, типографика, длительности.

Все размеры идут из одной шкалы, поэтому страницы выглядят единообразно.
"""
from __future__ import annotations

# --- 4px-шкала отступов -------------------------------------------------
SP_1, SP_2, SP_3, SP_4, SP_5, SP_6, SP_8 = 4, 8, 12, 16, 20, 24, 32

# --- типографика (pt) ---------------------------------------------------
FONT_STACK = ("Segoe UI Variable Text", "Segoe UI", "Inter", "Roboto", "Arial", "sans-serif")
TYPE_CAPTION = 8
TYPE_SMALL = 9
TYPE_BODY = 10
TYPE_LEAD = 11
TYPE_H3 = 12
TYPE_H2 = 15
TYPE_H1 = 23
TYPE_DISPLAY = 30

# --- длительности (мс) --------------------------------------------------
DUR_INSTANT = 90
DUR_FAST = 140
DUR_BASE = 220
DUR_SLOW = 340
DUR_PAGE = 300

# --- брейкпоинты по ширине окна ----------------------------------------
BP_COMPACT = 900
BP_MEDIUM = 1120
BP_WIDE = 1360
