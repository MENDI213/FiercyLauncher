"""Вкладка «Обновления и логи»."""
from __future__ import annotations

from PyQt5.QtWidgets import QHBoxLayout, QLabel, QPlainTextEdit, QTabWidget, QWidget

from animations.transitions import TransitionStack
from widgets.cards import InfoBanner, SectionCard
from widgets.log_highlighter import LogSeverityHighlighter
from widgets.progress import GlowProgressBar
from widgets.segmented import SegmentedControl


def build_updates_page(win) -> QWidget:
    scroll, layout = win._scroll_page()
    layout.addWidget(win._heading("СИСТЕМА", "Обновления и логи"))
    card = SectionCard("Лаунчер", "", "shield")
    win.update_status = QLabel("Проверка обновлений ещё не выполнялась.")
    win.update_status.setObjectName("StatusText")
    win.update_status.setWordWrap(True)
    card.body.addWidget(win.update_status)
    win.update_progress = GlowProgressBar()
    win.update_progress.setRange(0, 100)
    win.update_progress.hide()
    card.body.addWidget(win.update_progress)
    row = QHBoxLayout()
    row.setSpacing(10)
    win.check_updates_button = win._button("Проверить обновления", primary=True, icon="refresh")
    win.check_updates_button.clicked.connect(lambda: win.check_updates(silent=False))
    win.integrity_button = win._button("Проверить целостность", icon="shield")
    win.integrity_button.setToolTip("Проверить структуру и контрольные суммы файлов лаунчера.")
    win.integrity_button.clicked.connect(win.check_launcher_integrity)
    win.cancel_download_button = win._button("Отменить загрузку", danger=True)
    win.cancel_download_button.clicked.connect(win.cancel_update_download)
    win.cancel_download_button.hide()
    for b in (win.check_updates_button, win.integrity_button, win.cancel_download_button):
        row.addWidget(b)
    row.addStretch(1)
    card.body.addLayout(row)
    layout.addWidget(card)

    logs = SectionCard("Журнал", "", "log")
    win.log_view = QPlainTextEdit()
    win.game_log_view = QPlainTextEdit()
    for viewer in (win.log_view, win.game_log_view):
        viewer.setReadOnly(True)
        viewer.setLineWrapMode(QPlainTextEdit.NoWrap)
        viewer.setMinimumHeight(380)
        viewer.setObjectName("LogView")
    win.log_tabs = TransitionStack()
    win.log_tabs.addWidget(win.log_view)
    win.log_tabs.addWidget(win.game_log_view)
    switch = SegmentedControl([("Лаунчер", "list"), ("Minecraft", "cube")])
    switch.currentChanged.connect(win.log_tabs.setCurrentIndex)
    win.log_switch = switch
    logs.body.addWidget(switch)
    win.log_highlighters = (LogSeverityHighlighter(win.log_view.document()),
                            LogSeverityHighlighter(win.game_log_view.document()))
    logs.body.addWidget(win.log_tabs)
    row = QHBoxLayout()
    row.setSpacing(10)
    open_logs = win._button("Папка логов", icon="folder")
    open_logs.clicked.connect(win.open_log_folder)
    open_game = win._button("Логи игры", icon="folder")
    open_game.clicked.connect(win.open_game_logs_folder)
    clear = win._button("Очистить экран", ghost=True)
    clear.clicked.connect(lambda: (win.log_view.clear(), win.game_log_view.clear()))
    for b in (open_logs, open_game, clear):
        row.addWidget(b)
    row.addStretch(1)
    logs.body.addLayout(row)
    layout.addWidget(logs)
    layout.addStretch(1)
    return scroll
