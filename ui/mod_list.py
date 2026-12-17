"""Список установленных модов: модель + делегат. Нет виджета на строку — 1000 модов открываются мгновенно."""
from __future__ import annotations

from pathlib import Path

from PyQt5.QtCore import (QAbstractListModel, QModelIndex, QObject, QRect, QRectF, QRunnable, QSize, Qt,
                          QThreadPool, QTimer, pyqtSignal)
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import QAbstractItemView, QListView, QStyle, QStyledItemDelegate

from styles import theme_state as theme
from utils.mod_icons import read_mod_icon_bytes
from widgets.helpers import rounded_path

ROW_H = 52
ROLE_MOD = Qt.UserRole


class _IconSignals(QObject):
    ready = pyqtSignal(str, bytes)


class _IconJob(QRunnable):
    def __init__(self, path: str, signals: _IconSignals):
        super().__init__()
        self.path, self.signals = path, signals

    def run(self):
        data = read_mod_icon_bytes(self.path)
        self.signals.ready.emit(self.path, data or b"")


class ModsModel(QAbstractListModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._all: list[dict] = []
        self._rows: list[dict] = []
        self._query, self._mode = "", "all"
        self._icons: dict[str, QPixmap | None] = {}
        self._pending: set[str] = set()
        self._linked: dict = {}
        self._signals = _IconSignals()
        self._signals.ready.connect(self._icon_ready)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(2)

    # --- данные ---------------------------------------------------------
    def set_mods(self, mods: list[dict], linked: dict | None = None) -> None:
        self.beginResetModel()
        self._all = list(mods)
        self._linked = linked or {}
        self._rows = self._filtered()
        self.endResetModel()

    def set_filter(self, query: str, mode: str) -> int:
        self._query, self._mode = query.strip().casefold(), mode
        self.beginResetModel()
        self._rows = self._filtered()
        self.endResetModel()
        return len(self._rows)

    def _filtered(self) -> list[dict]:
        out = []
        for mod in self._all:
            enabled = bool(mod.get("enabled"))
            if self._query and self._query not in str(mod.get("name", "")).casefold():
                continue
            if (self._mode == "enabled" and not enabled) or (self._mode == "disabled" and enabled):
                continue
            out.append(mod)
        return out

    def total(self) -> int:
        return len(self._all)

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or not 0 <= index.row() < len(self._rows):
            return None
        mod = self._rows[index.row()]
        if role == ROLE_MOD:
            return mod
        if role == Qt.DisplayRole:
            return mod.get("name", "")
        return None

    # --- иконки (лениво, в фоне) -----------------------------------------
    def icon_for(self, mod: dict) -> QPixmap | None:
        path = str(mod.get("path", ""))
        if path in self._icons:
            return self._icons[path]
        if path and path not in self._pending:
            self._pending.add(path)
            self._pool.start(_IconJob(path, self._signals))
        return None

    def _icon_ready(self, path: str, payload: bytes) -> None:
        pix = QPixmap()
        ok = bool(payload) and pix.loadFromData(payload)
        self._icons[path] = pix.scaled(64, 64, Qt.KeepAspectRatio, Qt.SmoothTransformation) if ok else None
        self._pending.discard(path)
        for row, mod in enumerate(self._rows):
            if str(mod.get("path", "")) == path:
                idx = self.index(row)
                self.dataChanged.emit(idx, idx)

    def is_linked(self, name: str) -> bool:
        info = self._linked.get(name)
        return isinstance(info, dict) and bool(info.get("project_id"))


class ModDelegate(QStyledItemDelegate):
    SWITCH_W, SWITCH_H = 38, 22

    def sizeHint(self, option, index):
        return QSize(option.rect.width(), ROW_H)

    @staticmethod
    def switch_rect(row: QRect) -> QRect:
        return QRect(row.left() + 14, row.center().y() - 11, ModDelegate.SWITCH_W, ModDelegate.SWITCH_H)

    def paint(self, p: QPainter, option, index):
        mod = index.data(ROLE_MOD) or {}
        model: ModsModel = index.model()
        enabled = bool(mod.get("enabled"))
        p.save()
        p.setRenderHint(QPainter.Antialiasing, True)
        row = QRectF(option.rect).adjusted(2, 2, -2, -2)
        hovered = bool(option.state & QStyle.State_MouseOver)
        selected = bool(option.state & QStyle.State_Selected)
        if selected:
            p.fillPath(rounded_path(row, 12), theme.qcolor("accent", 0.20))
        elif hovered:
            p.fillPath(rounded_path(row, 12), theme.qcolor("text", 0.05))
        # переключатель
        sw = QRectF(self.switch_rect(option.rect))
        track = theme.qcolor("accent") if enabled else theme.mix(theme.qcolor("panel_alt"), theme.qcolor("border"), 0.8)
        p.setPen(Qt.NoPen)
        p.setBrush(track)
        p.drawRoundedRect(sw, sw.height() / 2, sw.height() / 2)
        d = sw.height() - 6
        x = sw.right() - d - 3 if enabled else sw.left() + 3
        p.setBrush(QColor("#FFFFFF") if enabled else theme.lighten(theme.qcolor("muted"), 0.3))
        p.drawEllipse(QRectF(x, sw.center().y() - d / 2, d, d))
        # иконка
        icon_rect = QRectF(sw.right() + 14, row.center().y() - 17, 34, 34)
        pix = model.icon_for(mod)
        p.setBrush(theme.qcolor("panel_alt"))
        p.drawRoundedRect(icon_rect, 9, 9)
        if pix is not None:
            p.setClipPath(rounded_path(icon_rect, 9))
            p.drawPixmap(icon_rect.toRect(), pix)
            p.setClipping(False)
        else:
            p.setPen(theme.qcolor("muted"))
            f = QFont(option.font)
            f.setBold(True)
            f.setPointSizeF(10)
            p.setFont(f)
            p.drawText(icon_rect, Qt.AlignCenter, (str(mod.get("name", "?"))[:1] or "?").upper())
        # текст
        text_left = icon_rect.right() + 12
        size = float(mod.get("size", 0)) / (1024 * 1024)
        size_text = f"{size:.1f} МБ"
        fm = QFontMetrics(option.font)
        size_w = fm.horizontalAdvance(size_text) + 8
        name_rect = QRectF(text_left, row.top() + 6, row.right() - text_left - size_w - 18, 20)
        name = str(mod.get("name", ""))
        shown = name[:-9] if name.lower().endswith(".disabled") else name
        title_font = QFont(option.font)
        title_font.setWeight(QFont.DemiBold)
        p.setFont(title_font)
        p.setPen(theme.qcolor("text") if enabled else theme.qcolor("muted"))
        p.drawText(name_rect, Qt.AlignVCenter | Qt.AlignLeft, QFontMetrics(title_font).elidedText(shown, Qt.ElideMiddle, int(name_rect.width())))
        sub = []
        if model.is_linked(name):
            sub.append("Modrinth")
        if not enabled:
            sub.append("отключён")
        if sub:
            small = QFont(option.font)
            small.setPointSizeF(max(7.5, small.pointSizeF() - 1.5))
            p.setFont(small)
            p.setPen(theme.qcolor("accent2", 0.9) if enabled else theme.qcolor("muted"))
            p.drawText(QRectF(text_left, row.top() + 26, name_rect.width(), 16), Qt.AlignVCenter | Qt.AlignLeft, "  ·  ".join(sub))
        p.setFont(option.font)
        p.setPen(theme.qcolor("muted"))
        p.drawText(QRectF(row.right() - size_w - 12, row.top(), size_w, row.height()), Qt.AlignVCenter | Qt.AlignRight, size_text)
        p.restore()


class InstalledModsView(QListView):
    toggled = pyqtSignal(str, bool)
    openRequested = pyqtSignal(str)
    contextRequested = pyqtSignal(str, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.model_ = ModsModel(self)
        self.setModel(self.model_)
        self.setItemDelegate(ModDelegate(self))
        self.setUniformItemSizes(True)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setMouseTracking(True)
        self.setFrameShape(QListView.NoFrame)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._context)
        self.verticalScrollBar().setSingleStep(26)

    def set_mods(self, mods, linked=None):
        keep = self.current_mod_name()
        self.model_.set_mods(mods, linked)
        if keep:
            self.select_name(keep)

    def set_filter(self, query: str, mode: str) -> int:
        return self.model_.set_filter(query, mode)

    def count(self) -> int:
        return self.model_.rowCount()

    def current_mod(self) -> dict | None:
        idx = self.currentIndex()
        return idx.data(ROLE_MOD) if idx.isValid() else None

    def current_mod_name(self) -> str:
        mod = self.current_mod()
        return str(mod.get("name", "")) if mod else ""

    def select_name(self, name: str) -> None:
        for row in range(self.model_.rowCount()):
            mod = self.model_.index(row).data(ROLE_MOD)
            if mod and mod.get("name") == name:
                self.setCurrentIndex(self.model_.index(row))
                return

    def mousePressEvent(self, event):
        idx = self.indexAt(event.pos())
        if idx.isValid() and event.button() == Qt.LeftButton:
            rect = self.visualRect(idx)
            if ModDelegate.switch_rect(rect).adjusted(-6, -6, 6, 6).contains(event.pos()):
                mod = idx.data(ROLE_MOD) or {}
                self.setCurrentIndex(idx)
                self.toggled.emit(str(mod.get("name", "")), not bool(mod.get("enabled")))
                return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        idx = self.indexAt(event.pos())
        if idx.isValid():
            self.openRequested.emit(str((idx.data(ROLE_MOD) or {}).get("name", "")))
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event):
        mod = self.current_mod()
        if mod and event.key() == Qt.Key_Space:
            self.toggled.emit(str(mod.get("name", "")), not bool(mod.get("enabled")))
            return
        super().keyPressEvent(event)

    def _context(self, pos):
        idx = self.indexAt(pos)
        if idx.isValid():
            self.setCurrentIndex(idx)
            self.contextRequested.emit(str((idx.data(ROLE_MOD) or {}).get("name", "")),
                                       self.viewport().mapToGlobal(pos))
