"""Центр активности: загрузки и уведомления. Выезжает справа, карточки вместо плоских списков."""
from __future__ import annotations

from PyQt5.QtCore import QByteArray, QPoint, QPropertyAnimation, QRectF, Qt, pyqtSignal
from PyQt5.QtGui import QPainter
from PyQt5.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy,
                             QVBoxLayout, QWidget)

from animations.transitions import TransitionStack

from animations import easing
from animations.animator import motion_enabled
from styles import theme_state as theme
from ui.controls import SmoothScrollArea, WheelSafeComboBox
from widgets.buttons import FancyButton, IconButton
from widgets.cards import EmptyState
from widgets.progress import GlowProgressBar
from widgets.segmented import SegmentedControl

ACTIVE = {"queued", "downloading", "paused", "cancelling"}
KINDS = (("info", "Инфо"), ("success", "Успех"), ("warning", "Важно"), ("error", "Ошибки"))
KIND_COLOR = {"info": "accent2", "success": "success", "warning": "danger", "error": "danger"}
SPEED_PRESETS = ((0, "Без лимита"), (5, "5 Мбит/с"), (10, "10 Мбит/с"), (25, "25 Мбит/с"),
                 (50, "50 Мбит/с"), (100, "100 Мбит/с"))


class DownloadRow(QFrame):
    pauseRequested = pyqtSignal(str)
    resumeRequested = pyqtSignal(str)
    cancelRequested = pyqtSignal(str)
    removeRequested = pyqtSignal(str)

    def __init__(self, task_id: str, parent=None):
        super().__init__(parent)
        self.task_id = task_id
        self._state = "queued"
        self.setObjectName("DownloadTaskCard")
        box = QVBoxLayout(self)
        box.setContentsMargins(14, 12, 12, 12)
        box.setSpacing(6)
        head = QHBoxLayout()
        head.setSpacing(8)
        self.title = QLabel("Загрузка")
        self.title.setObjectName("DownloadTaskTitle")
        self.title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        head.addWidget(self.title, 1)
        self.state = QLabel("")
        self.state.setObjectName("DownloadTaskState")
        head.addWidget(self.state)
        self.pause_button = IconButton("minus", 28, "Пауза")
        self.pause_button.clicked.connect(self._toggle_pause)
        self.remove_button = IconButton("x", 28, "Отменить")
        self.remove_button.clicked.connect(self._remove_or_cancel)
        head.addWidget(self.pause_button)
        head.addWidget(self.remove_button)
        box.addLayout(head)
        self.progress = GlowProgressBar()
        self.progress.setFixedHeight(6)
        box.addWidget(self.progress)
        self.details = QLabel("")
        self.details.setObjectName("SmallNote")
        self.details.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        box.addWidget(self.details)

    def _toggle_pause(self):
        (self.resumeRequested if self._state == "paused" else self.pauseRequested).emit(self.task_id)

    def _remove_or_cancel(self):
        (self.cancelRequested if self._state in ACTIVE else self.removeRequested).emit(self.task_id)

    def update_task(self, task: dict) -> None:
        self._state = str(task.get("state", "queued"))
        self.title.setText(str(task.get("title", "Загрузка"))[:100])
        self.state.setText(str(task.get("state_label", "В очереди")).upper())
        speed = str(task.get("speed_label", "")).strip()
        details = str(task.get("details", ""))[:200]
        text = "  ·  ".join(x for x in (speed, details) if x)
        self.details.setText(text)
        self.details.setVisible(bool(text))
        percent = int(task.get("progress", -1))
        if percent < 0:
            self.progress.setRange(0, 0)
        else:
            self.progress.setRange(0, 100)
            self.progress.setValue(max(0, min(100, percent)))
        can_pause = bool(task.get("can_pause", False)) and self._state in {"downloading", "paused"}
        self.pause_button.setVisible(can_pause)
        self.pause_button.setIconName("play" if self._state == "paused" else "minus")
        self.pause_button.setToolTip("Продолжить" if self._state == "paused" else "Пауза")
        active = self._state in ACTIVE
        self.remove_button.setIconName("x" if active else "trash")
        self.remove_button.setToolTip("Отменить" if active else "Убрать из списка")


class NotificationRow(QFrame):
    clicked = pyqtSignal(str)

    def __init__(self, item: dict, parent=None):
        super().__init__(parent)
        self.setObjectName("NoteRow")
        self.nid = str(item.get("id", ""))
        self.kind = str(item.get("kind", "info"))
        self.unread = not item.get("read", False)
        self.setCursor(Qt.PointingHandCursor if self.unread else Qt.ArrowCursor)
        box = QVBoxLayout(self)
        box.setContentsMargins(18, 10, 12, 10)
        box.setSpacing(2)
        head = QHBoxLayout()
        title = QLabel(str(item.get("title", "Уведомление")))
        title.setObjectName("RowTitle")
        title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        stamp = QLabel(str(item.get("time_label", ""))[-11:] or "")
        stamp.setObjectName("SmallNote")
        head.addWidget(title, 1)
        head.addWidget(stamp)
        box.addLayout(head)
        message = QLabel(str(item.get("message", "")))
        message.setObjectName("Muted")
        message.setWordWrap(True)
        message.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        message.setMaximumHeight(62)
        message.setToolTip(str(item.get("message", "")))
        box.addWidget(message)

    def paintEvent(self, e):
        super().paintEvent(e)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        color = theme.qcolor(KIND_COLOR.get(self.kind, "accent2"), 1.0 if self.unread else 0.4)
        p.setPen(Qt.NoPen)
        p.setBrush(color)
        p.drawRoundedRect(QRectF(6, 10, 3.5, self.height() - 20), 1.8, 1.8)
        p.end()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.unread:
            self.clicked.emit(self.nid)
        super().mouseReleaseEvent(e)


def _scroll_host() -> tuple[QScrollArea, QVBoxLayout]:
    scroll = SmoothScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    host = QWidget()
    lay = QVBoxLayout(host)
    lay.setContentsMargins(0, 0, 6, 0)
    lay.setSpacing(8)
    lay.addStretch(1)
    scroll.setWidget(host)
    return scroll, lay


class ActivityDrawer(QFrame):
    pauseRequested = pyqtSignal(str)
    resumeRequested = pyqtSignal(str)
    cancelRequested = pyqtSignal(str)
    removeRequested = pyqtSignal(str)
    speedLimitChanged = pyqtSignal(int)
    notificationRead = pyqtSignal(str)
    filtersChanged = pyqtSignal(dict)
    clearAllRequested = pyqtSignal()
    closeRequested = pyqtSignal()

    def __init__(self, parent=None, speed_limit_mbps: int = 0, filters: dict | None = None):
        super().__init__(parent)
        self.setObjectName("ActivityDrawer")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._filters = {k: True for k, _ in KINDS}
        self._filters.update({k: bool(v) for k, v in (filters or {}).items() if k in self._filters})
        self._rows: dict[str, DownloadRow] = {}
        self._slide: QPropertyAnimation | None = None
        self._hiding = False
        box = QVBoxLayout(self)
        box.setContentsMargins(16, 16, 12, 14)
        box.setSpacing(12)

        head = QHBoxLayout()
        title = QLabel("Центр активности")
        title.setObjectName("ActivityTitle")
        head.addWidget(title, 1)
        self.counter_label = QLabel("")
        self.counter_label.setObjectName("SmallNote")
        head.addWidget(self.counter_label)
        close = IconButton("x", 32, "Закрыть")
        close.clicked.connect(self.closeRequested)
        head.addWidget(close)
        box.addLayout(head)

        self.switch = SegmentedControl([("Загрузки", "download"), ("Уведомления", "bell")], height=38)
        box.addWidget(self.switch)
        self.pages = TransitionStack(self)
        self.switch.currentChanged.connect(self._select_page)
        box.addWidget(self.pages, 1)

        # ── загрузки ────────────────────────────────────────────────
        dl = QWidget()
        dlb = QVBoxLayout(dl)
        dlb.setContentsMargins(0, 0, 0, 0)
        dlb.setSpacing(10)
        speed = QFrame()
        speed.setObjectName("DownloadSpeedCard")
        sr = QHBoxLayout(speed)
        sr.setContentsMargins(14, 8, 8, 8)
        cap = QLabel("Лимит скорости")
        cap.setObjectName("RowTitle")
        sr.addWidget(cap, 1)
        self.speed_combo = WheelSafeComboBox()
        self.speed_combo.setFixedWidth(150)
        presets = list(SPEED_PRESETS)
        if speed_limit_mbps not in [v for v, _ in presets]:
            presets.append((int(speed_limit_mbps), f"{int(speed_limit_mbps)} Мбит/с"))
        for value, label in presets:
            self.speed_combo.addItem(label, value)
        self.speed_combo.setCurrentIndex(max(0, self.speed_combo.findData(int(speed_limit_mbps))))
        self.speed_combo.currentIndexChanged.connect(lambda _i: self.speedLimitChanged.emit(int(self.speed_combo.currentData() or 0)))
        sr.addWidget(self.speed_combo)
        dlb.addWidget(speed)
        self.download_scroll, self.download_list_layout = _scroll_host()
        self.download_list_host = self.download_scroll.widget()
        dlb.addWidget(self.download_scroll, 1)
        self.empty_downloads = EmptyState("download", "Нет загрузок", "Здесь появятся установки версий, сборок и модов.")
        dlb.addWidget(self.empty_downloads, 1)
        self.pages.addWidget(dl)

        # ── уведомления ─────────────────────────────────────────────
        nt = QWidget()
        ntb = QVBoxLayout(nt)
        ntb.setContentsMargins(0, 0, 0, 0)
        ntb.setSpacing(10)
        chips = QHBoxLayout()
        chips.setSpacing(6)
        self._chip_buttons = {}
        for key, label in KINDS:
            b = FancyButton(label)
            b.setObjectName("ChipButton")
            b.setCheckable(True)
            b.setMinimumHeight(32)
            b.setChecked(self._filters[key])
            b.toggled.connect(lambda on, k=key: self._filter_changed(k, on))
            self._chip_buttons[key] = b
            chips.addWidget(b)
        ntb.addLayout(chips)
        self.note_scroll, self.note_layout = _scroll_host()
        ntb.addWidget(self.note_scroll, 1)
        self.empty_notes = EmptyState("bell", "Пусто", "Нет уведомлений по выбранным фильтрам.")
        ntb.addWidget(self.empty_notes, 1)
        self.clear_button = FancyButton("Очистить все уведомления")
        self.clear_button.setObjectName("GhostButton")
        self.clear_button.setIconName("trash")
        self.clear_button.clicked.connect(self.clearAllRequested)
        ntb.addWidget(self.clear_button)
        self.pages.addWidget(nt)
        QFrame.hide(self)

    # ── совместимость со старым API ──────────────────────────────────────
    def _select_page(self, index: int) -> None:
        self.pages.setCurrentIndex(index)
        self.switch.setCurrent(index, emit=False)

    def _filter_changed(self, key: str, enabled: bool) -> None:
        self._filters[key] = bool(enabled)
        self.filtersChanged.emit(dict(self._filters))

    def show_downloads(self) -> None:
        self._select_page(0)
        self._slide_in()

    def show_notifications(self) -> None:
        self._select_page(1)
        self._slide_in()

    def filter_state(self) -> dict:
        return dict(self._filters)

    # ── анимация появления ───────────────────────────────────────────────
    def _slide_in(self) -> None:
        self._hiding = False
        if self.isVisible() and (self._slide is None or self._slide.state() != QPropertyAnimation.Running):
            self.raise_()
            return
        end = self.pos()
        QFrame.show(self)
        self.raise_()
        if not motion_enabled():
            return
        self.move(end + QPoint(self.width() + 24, 0))
        self._slide = QPropertyAnimation(self, QByteArray(b"pos"), self)
        self._slide.setDuration(340)
        self._slide.setEasingCurve(easing.OUT)
        self._slide.setEndValue(end)
        self._slide.start()

    def hide(self) -> None:  # noqa: A003 - сохраняем имя для внешнего кода
        if not self.isVisible() or self._hiding:
            return
        if not motion_enabled():
            QFrame.hide(self)
            return
        self._hiding = True
        end = self.pos() + QPoint(self.width() + 24, 0)
        origin = self.pos()
        anim = QPropertyAnimation(self, QByteArray(b"pos"), self)
        anim.setDuration(230)
        anim.setEasingCurve(easing.IN)
        anim.setEndValue(end)

        def done():
            QFrame.hide(self)
            self.move(origin)
            self._hiding = False

        anim.finished.connect(done)
        anim.start(QPropertyAnimation.DeleteWhenStopped)
        self._slide = anim

    # ── данные ───────────────────────────────────────────────────────────
    def update_downloads(self, tasks: list[dict]) -> None:
        incoming = {str(t["id"]): t for t in tasks if t.get("id")}
        for task_id in list(self._rows):
            if task_id not in incoming:
                row = self._rows.pop(task_id)
                self.download_list_layout.removeWidget(row)
                row.deleteLater()
        self.empty_downloads.setVisible(not incoming)
        self.download_scroll.setVisible(bool(incoming))
        for task_id, task in incoming.items():
            row = self._rows.get(task_id)
            if row is None:
                row = DownloadRow(task_id, self.download_list_host)
                for sig in ("pauseRequested", "resumeRequested", "cancelRequested", "removeRequested"):
                    getattr(row, sig).connect(getattr(self, sig))
                self._rows[task_id] = row
                self.download_list_layout.insertWidget(max(0, self.download_list_layout.count() - 1), row)
            row.update_task(task)
        active = sum(1 for t in incoming.values() if t.get("state") in ACTIVE)
        self.switch._items[0] = (f"Загрузки · {active}" if active else "Загрузки", "download")
        self.switch.update()
        if self.pages.currentIndex() == 0:
            self.counter_label.setText(f"{active} активн. из {len(incoming)}" if incoming else "")

    def update_notifications(self, notifications: list[dict]) -> None:
        while self.note_layout.count() > 1:
            item = self.note_layout.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        shown = 0
        unread = sum(1 for n in notifications if not n.get("read", False))
        filtering = any(self._filters.values())
        for item in reversed(notifications):
            if filtering and not self._filters.get(str(item.get("kind", "info")), True):
                continue
            row = NotificationRow(item)
            row.clicked.connect(self.notificationRead)
            self.note_layout.insertWidget(self.note_layout.count() - 1, row)
            shown += 1
        self.empty_notes.setVisible(shown == 0)
        self.note_scroll.setVisible(shown > 0)
        self.clear_button.setVisible(bool(notifications))
        self.switch._items[1] = (f"Уведомления · {unread}" if unread else "Уведомления", "bell")
        self.switch.update()
        if self.pages.currentIndex() == 1:
            self.counter_label.setText(f"{shown} шт.")
