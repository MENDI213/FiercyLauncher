"""Генератор QSS для всего лаунчера. Единственный источник стилей."""
from __future__ import annotations

from typing import Any

from PyQt5.QtGui import QColor

from styles.tokens import FONT_STACK


def _rgba(value: str, alpha: float) -> str:
    c = QColor(str(value))
    return f"rgba({c.red()},{c.green()},{c.blue()},{max(0, min(255, round(255 * alpha)))})"


def build_stylesheet(data: dict[str, Any]) -> str:
    p, g = data["palette"], data["geometry"]
    scale = g["density"] / 100.0
    pt = lambda n: f"{max(7, round(n * scale * 10) / 10)}pt"  # noqa: E731
    fonts = ", ".join(f"'{f}'" if " " in f else f for f in
                      (str(g["font_family"]).replace("'", ""),) + FONT_STACK)
    # Qt рисует углы квадратными, если радиус больше половины высоты элемента — ограничиваем.
    rw, rc, rb, rk = (min(int(g["window_radius"]), 32), min(int(g["card_radius"]), 26),
                      min(int(g["button_radius"]), 22), min(int(g["control_radius"]), 18))
    op = max(35, min(100, int(g.get("panel_opacity", 88)))) / 100.0
    window = QColor(str(p["window"])).name()
    window2 = QColor(str(p["panel_alt"])).name()
    panel = _rgba(p["panel"], op)
    panel_alt = _rgba(p["panel_alt"], op)
    sidebar = _rgba(p["sidebar"], max(op, 0.7))
    inp = _rgba(p["input"], max(op, 0.6))
    border = _rgba(p["border"], 0.9)
    border_soft = _rgba(p["border"], 0.55)
    text, muted, accent, accent2 = p["text"], p["muted"], p["accent"], p["accent2"]
    danger, success = p["danger"], p["success"]
    if g["background_gradient"]:
        win_bg = f"qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 {window}, stop:1 {window2})"
    else:
        win_bg = window
    return f"""
* {{ font-family: {fonts}; font-size: {pt(10)}; outline: 0; }}
QWidget {{ color: {text}; background: transparent; }}
QMainWindow {{ background: {window}; }}
#WindowRoot {{ background: {win_bg}; border: 1px solid {border}; border-radius: {rw}px; }}
#TitleBar {{ background: transparent; border: 0; }}
#WindowTitle {{ color: {text}; font-size: {pt(11)}; font-weight: 800; letter-spacing: 2px; }}
#VersionTag {{ color: {muted}; background: {panel_alt}; border-radius: 8px; padding: 3px 9px; font-size: {pt(8)}; font-weight: 700; }}
#StatusPill {{ color: {success}; background: {panel_alt}; border: 1px solid {border}; border-radius: 11px; padding: 6px 12px; font-size: {pt(8)}; font-weight: 800; letter-spacing: 1px; }}
#StatusPill[state="busy"] {{ color: {accent2}; }}
#StatusPill[state="error"] {{ color: {danger}; }}

/* --- Sidebar --- */
#Sidebar {{ background: {sidebar}; border: 1px solid {border_soft}; border-radius: {rc}px; }}
#NavSection {{ color: {muted}; font-size: {pt(8)}; font-weight: 800; letter-spacing: 2px; padding: 2px 8px 8px; }}
#NavButton {{ background: transparent; border: 0; }}

/* --- Типографика --- */
#Eyebrow {{ color: {accent2}; font-size: {pt(8)}; font-weight: 800; letter-spacing: 2px; }}
#PageHeading {{ color: {text}; font-size: {pt(23)}; font-weight: 800; }}
#HeroTitle {{ color: {text}; font-size: {pt(26)}; font-weight: 800; }}
#HeroSub {{ color: {muted}; font-size: {pt(11)}; }}
#CardTitle {{ color: {text}; font-size: {pt(12)}; font-weight: 700; }}
#RowTitle {{ color: {text}; font-size: {pt(10)}; font-weight: 600; }}
#EmptyTitle {{ color: {text}; font-size: {pt(12)}; font-weight: 700; }}
#StatValue {{ color: {text}; font-size: {pt(12)}; font-weight: 700; }}
#Muted {{ color: {muted}; }}
#StatusText {{ color: {text}; font-weight: 600; }}
#SmallNote {{ color: {muted}; font-size: {pt(8)}; }}
#SectionTitle {{ color: {muted}; font-size: {pt(8)}; font-weight: 800; letter-spacing: 1.5px; }}

/* --- Поверхности --- */
#Card, #ActionGroup, #StatTile {{ background: {panel}; border: 1px solid {border_soft}; border-radius: {rc}px; }}
#StatTile {{ background: {panel_alt}; border-radius: {rk + 2}px; }}
#HeroCard {{ background: {panel}; border: 1px solid {border}; border-radius: {rc + 2}px; }}
#HeroBanner {{ background: transparent; border: 0; }}
#CardIcon, #EmptyIcon {{ background: {_rgba(accent, 0.14)}; border-radius: 12px; }}
#EmptyIcon {{ border-radius: 32px; background: {panel_alt}; }}
#Divider {{ background: {border_soft}; border: 0; }}
#InfoBanner {{ background: {_rgba(accent2, 0.10)}; border: 1px solid {_rgba(accent2, 0.30)}; border-radius: {rk + 2}px; }}
#InfoBanner[kind="success"] {{ background: {_rgba(success, 0.10)}; border-color: {_rgba(success, 0.35)}; }}
#InfoBanner[kind="warning"], #InfoBanner[kind="danger"] {{ background: {_rgba(danger, 0.10)}; border-color: {_rgba(danger, 0.35)}; }}
#Chip {{ background: {panel_alt}; color: {muted}; border: 1px solid {border_soft}; border-radius: 10px; padding: 3px 10px; font-size: {pt(8)}; font-weight: 700; letter-spacing: 0.5px; }}
#Chip[tone="accent"] {{ color: {text}; background: {_rgba(accent, 0.22)}; border-color: {_rgba(accent, 0.5)}; }}
#Chip[tone="success"] {{ color: {success}; background: {_rgba(success, 0.12)}; border-color: {_rgba(success, 0.35)}; }}
#Chip[tone="warning"], #Chip[tone="danger"] {{ color: {danger}; background: {_rgba(danger, 0.12)}; border-color: {_rgba(danger, 0.35)}; }}
#Pill {{ background: {_rgba(accent, 0.18)}; color: {text}; border: 1px solid {_rgba(accent, 0.4)}; border-radius: 10px; padding: 3px 10px; font-size: {pt(8)}; font-weight: 800; letter-spacing: 1px; }}
#PromoBanner {{ background: {panel_alt}; border-radius: {rc}px; border: 1px solid {border_soft}; }}
#SettingsRail {{ background: {panel}; border: 1px solid {border_soft}; border-radius: {rc}px; }}
#SaveBar {{ background: {_rgba(p['sidebar'], 0.96)}; border: 1px solid {border}; border-radius: {rc}px; }}
#SaveBar[dirty="true"] {{ border-color: {_rgba(accent, 0.7)}; }}
#DirtyLabel {{ color: {muted}; font-weight: 600; }}
#DirtyLabel[dirty="true"] {{ color: {accent2}; }}
#Preview {{ background: {panel_alt}; border: 1px solid {border_soft}; border-radius: {rc}px; }}
#ProfileRow {{ background: {panel}; border: 1px solid {border_soft}; border-radius: {rc - 2}px; }}
#ProfileRow[selected="true"] {{ background: {_rgba(accent, 0.14)}; border-color: {_rgba(accent, 0.65)}; }}
#ProfileRow:hover {{ border-color: {_rgba(accent, 0.5)}; }}
#Glyph {{ color: {text}; font-weight: 900; border-radius: 13px; background: qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 {accent}, stop:1 {accent2}); }}
#GlyphZombi {{ color: #fff; font-weight: 900; border-radius: 13px; background: qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 #7d2939, stop:0.55 #d44c55, stop:1 #ef9b55); }}
#StatusDot {{ color: {muted}; font-size: {pt(8)}; }}
#StatusDot[ok="true"] {{ color: {success}; }}
#InstalledModIcon {{ background: {panel_alt}; border-radius: 10px; }}

/* --- Поля ввода --- */
QLineEdit, QSpinBox, QDoubleSpinBox, QPlainTextEdit, QKeySequenceEdit {{ background: {inp}; border: 1px solid {border}; border-radius: {rk}px; padding: 8px 12px; selection-background-color: {p['selection']}; min-height: 22px; }}
QLineEdit:hover, QSpinBox:hover, QKeySequenceEdit:hover {{ border-color: {_rgba(accent, 0.5)}; }}
QLineEdit:focus, QSpinBox:focus, QPlainTextEdit:focus, QKeySequenceEdit:focus {{ border: 1px solid {accent}; background: {_rgba(p['input'], 1.0)}; }}
QLineEdit:disabled, QSpinBox:disabled {{ color: {muted}; }}
QSpinBox::up-button, QSpinBox::down-button {{ width: 0; border: 0; }}
QLineEdit#SettingsSearch, QLineEdit#SearchField {{ border-radius: {rb + 4}px; padding: 10px 16px; }}
QComboBox {{ background: {inp}; border: 1px solid {border}; border-radius: {rk}px; padding: 8px 12px; min-height: 22px; }}
QComboBox:hover {{ border-color: {_rgba(accent, 0.55)}; }}
QComboBox:focus, QComboBox:on {{ border-color: {accent}; }}
QComboBox:disabled {{ color: {muted}; }}
QComboBox::drop-down {{ width: 28px; border: 0; subcontrol-origin: padding; subcontrol-position: center right; }}
QComboBox::down-arrow {{ image: none; width: 0; height: 0; }}
QComboBox QAbstractItemView, QComboBoxPrivateContainer {{ background: {_rgba(p['panel'], 1.0)}; border: 1px solid {border}; border-radius: {rk}px; padding: 4px; outline: 0; selection-background-color: {_rgba(accent, 0.28)}; }}
QComboBoxPrivateContainer QFrame {{ border: 0; background: transparent; }}
QAbstractItemView::item {{ padding: 8px 10px; border-radius: {max(4, rk - 4)}px; min-height: 22px; }}
QAbstractItemView::item:hover {{ background: {_rgba(text, 0.07)}; }}
QAbstractItemView::item:selected {{ background: {_rgba(accent, 0.28)}; color: {text}; }}
QListWidget, QListView {{ background: transparent; border: 0; outline: 0; }}
QListWidget::item {{ border-radius: {rk}px; }}
#MyProfilesList::item, #MyProfilesList::item:selected, #MyProfilesList::item:hover {{ background: transparent; }}

/* --- Табы (без базовой линии: убирает светлую полоску) --- */
QTabWidget::pane {{ border: 0; background: transparent; top: 0; }}
QTabWidget::tab-bar {{ left: 0; }}
QTabBar {{ background: transparent; border: 0; qproperty-drawBase: 0; }}
QTabBar::tab {{ background: transparent; color: {muted}; padding: 9px 16px; margin-right: 4px; border: 0; border-radius: {rb}px; font-weight: 600; }}
QTabBar::tab:hover:!selected {{ color: {text}; background: {_rgba(text, 0.06)}; }}
QTabBar::tab:selected {{ color: {text}; background: {_rgba(accent, 0.22)}; }}
QTabBar::tear {{ width: 0; border: 0; }}

/* --- Скролл --- */
QScrollArea {{ background: transparent; border: 0; }}
QScrollBar:vertical {{ background: transparent; width: 12px; margin: 4px 2px; }}
QScrollBar::handle:vertical {{ background: {_rgba(text, 0.16)}; border-radius: 4px; min-height: 36px; margin: 0 2px; }}
QScrollBar::handle:vertical:hover {{ background: {_rgba(accent, 0.65)}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QScrollBar:horizontal {{ background: transparent; height: 12px; margin: 2px 4px; }}
QScrollBar::handle:horizontal {{ background: {_rgba(text, 0.16)}; border-radius: 4px; min-width: 36px; margin: 2px 0; }}
QScrollBar::handle:horizontal:hover {{ background: {_rgba(accent, 0.65)}; }}

/* --- Слайдер --- */
QSlider::groove:horizontal {{ height: 6px; border-radius: 3px; background: {_rgba(p['border'], 0.8)}; }}
QSlider::sub-page:horizontal {{ border-radius: 3px; background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 {accent}, stop:1 {accent2}); }}
QSlider {{ min-height: 26px; }}
QSlider::handle:horizontal {{ width: 14px; height: 14px; margin: -6px 0; border-radius: 9px; background: #FFFFFF; border: 2px solid {accent}; }}
QSlider::handle:horizontal:hover {{ border-color: {accent2}; }}

/* --- Прочее --- */
QToolTip {{ background: {_rgba(p['panel'], 1.0)}; color: {text}; border: 1px solid {border}; border-radius: 8px; padding: 6px 10px; }}
QMenu {{ background: {_rgba(p['panel'], 1.0)}; border: 1px solid {border}; border-radius: {rk}px; padding: 6px; }}
QMenu::item {{ padding: 8px 18px; border-radius: 8px; }}
QMenu::item:selected {{ background: {_rgba(accent, 0.28)}; }}
QMenu::separator {{ height: 1px; background: {border_soft}; margin: 5px 8px; }}
QSizeGrip {{ background: transparent; width: 14px; height: 14px; }}
QProgressBar {{ background: {inp}; border: 0; border-radius: 5px; }}
QPlainTextEdit {{ font-family: 'Cascadia Mono', 'Consolas', monospace; font-size: {pt(9)}; }}
QPushButton#ColorButton {{ background: {inp}; border: 1px solid {border}; border-radius: {rk}px; padding: 6px 10px; font-weight: 700; }}
QPushButton#ColorButton:hover {{ border-color: {accent}; }}
QLabel#AppearanceValue {{ color: {accent2}; font-weight: 800; }}
QPushButton#ModTypeFilter {{ background: {panel_alt}; border: 1px solid {border_soft}; border-radius: {rb}px; color: {muted}; font-weight: 700; padding: 8px 14px; }}
QPushButton#ModTypeFilter:hover {{ color: {text}; border-color: {_rgba(accent, 0.6)}; }}
QPushButton#ModTypeFilter:checked {{ color: {p['button_text']}; border-color: transparent; background: qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 {accent}, stop:1 {accent2}); }}

/* --- Toast / Drawer / Modrinth (используют общие токены) --- */
#ToastCard {{ background: {_rgba(p['panel'], 0.98)}; border: 1px solid {border}; border-radius: {rc - 4}px; }}
#ToastCard[kind="success"] {{ border-color: {_rgba(success, 0.6)}; }}
#ToastCard[kind="warning"], #ToastCard[kind="error"] {{ border-color: {_rgba(danger, 0.6)}; }}
#ToastTitle {{ font-weight: 800; }}
#ToastMessage {{ color: {muted}; }}
#ToastIcon {{ font-weight: 900; }}
QToolButton#ToastClose {{ border: 0; border-radius: 10px; color: {muted}; }}
QToolButton#ToastClose:hover {{ background: {_rgba(text, 0.1)}; color: {text}; }}
#ActivityDrawer {{ background: {_rgba(p['sidebar'], 1.0)}; border: 1px solid {border}; border-radius: {rc}px; }}
#ActivityTitle {{ font-size: {pt(13)}; font-weight: 800; }}
#NoteRow {{ background: {panel_alt}; border: 1px solid {border_soft}; border-radius: {rk + 2}px; }}
#NoteRow:hover {{ border-color: {_rgba(accent, 0.45)}; }}
#DownloadTaskCard, #DownloadSpeedCard {{ background: {panel_alt}; border: 1px solid {border_soft}; border-radius: {rk + 2}px; }}
#DownloadTaskTitle {{ font-weight: 700; }}
#DownloadTaskState {{ color: {muted}; font-size: {pt(8)}; font-weight: 700; }}
QFrame#ModrinthProjectCard {{ background: {panel}; border: 1px solid {border_soft}; border-radius: {rc}px; }}
QFrame#ModrinthProjectCard:hover {{ border-color: {_rgba(accent, 0.6)}; background: {_rgba(p['panel_alt'], op)}; }}
QLabel#ModrinthProjectIcon {{ background: {panel_alt}; border-radius: 14px; }}
QLabel#ModrinthProjectTitle {{ font-size: {pt(11)}; font-weight: 800; }}
QLabel#ModrinthProjectDescription {{ color: {muted}; }}
QLabel#ModrinthProjectMeta, QLabel#ModrinthProjectTags, QLabel#ModrinthProjectAuthor {{ color: {muted}; font-size: {pt(8)}; }}
QLabel#ModrinthProjectTypeBadge {{ background: {_rgba(accent, 0.2)}; border-radius: 8px; padding: 2px 8px; font-size: {pt(7)}; font-weight: 800; }}
QLabel#ModrinthProjectState {{ color: {muted}; font-weight: 700; }}
QLabel#ModrinthProjectState[state="installed"] {{ color: {success}; }}
QLabel#ModrinthProjectState[state="failed"] {{ color: {danger}; }}
QLabel#ModrinthProjectState[state="downloading"], QLabel#ModrinthProjectState[state="queued"] {{ color: {accent2}; }}
QWidget#ModrinthCatalogContent, QWidget#ModrinthDetailsDialog {{ background: transparent; }}
QFrame#CatalogDevelopmentNotice {{ background: transparent; border: 0; }}
QLabel#CatalogDevelopmentTitle {{ color: {text}; font-size: {pt(20)}; font-weight: 800; }}
QLabel#CatalogDevelopmentMessage {{ color: {muted}; font-size: {pt(10)}; }}
QScrollArea#ModrinthCatalogScroll, QScrollArea#ModrinthDetailsScroll, QScrollArea#ModrinthGalleryScroll {{ background: transparent; border: 0; }}
QFrame#ModrinthDetailsHeader, QFrame#ModrinthDetailsFooter {{ background: {panel}; border: 1px solid {border_soft}; border-radius: {rc}px; }}
QPushButton#ModrinthActionButton, QPushButton#ModrinthRetryButton, QPushButton#ModrinthQueuedButton,
QPushButton#ModrinthDownloadingButton, QPushButton#ModrinthInstalledButton {{ border-radius: {rb}px; padding: 8px 14px; font-weight: 700; border: 1px solid {border}; background: {panel_alt}; }}
QPushButton#ModrinthActionButton {{ border: 0; color: {p['button_text']}; background: qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 {accent}, stop:1 {accent2}); }}
QPushButton#ModrinthActionButton:hover {{ background: qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 {accent2}, stop:1 {accent}); }}
QPushButton#ModrinthInstalledButton {{ color: {success}; border-color: {_rgba(success, 0.5)}; }}
QPushButton#ModrinthRetryButton {{ color: {danger}; border-color: {_rgba(danger, 0.5)}; }}
QListWidget#NotificationHistoryList {{ background: transparent; border: 0; }}
"""
