from __future__ import annotations

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QLabel

from config.version import LAUNCHER_VERSION
from widgets.window_controls import BellButton, BrandLogo, WindowControlButton


class TitleBar(QFrame):
    """Собственная панель окна: бренд, статус, уведомления, управление окном."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.setObjectName("TitleBar")
        self.setFixedHeight(60)
        self._drag_offset = None
        row = QHBoxLayout(self)
        row.setContentsMargins(20, 0, 12, 0)
        row.setSpacing(12)
        row.addWidget(BrandLogo(34), 0, Qt.AlignVCenter)
        title = QLabel("FIERCY")
        title.setObjectName("WindowTitle")
        row.addWidget(title, 0, Qt.AlignVCenter)
        version = QLabel(LAUNCHER_VERSION)
        version.setObjectName("VersionTag")
        row.addWidget(version, 0, Qt.AlignVCenter)
        row.addStretch(1)
        self.notifications_button = BellButton()
        self.notifications_button.setToolTip("История уведомлений")
        self.notifications_button.clicked.connect(window.toggle_notifications)
        row.addWidget(self.notifications_button, 0, Qt.AlignVCenter)
        self.status = QLabel("●  ГОТОВ")
        self.status.setObjectName("StatusPill")
        row.addWidget(self.status, 0, Qt.AlignVCenter)
        row.addSpacing(6)
        for kind, tooltip, callback in (("min", "Свернуть", window.showMinimized),
                                        ("max", "Развернуть", window.toggle_maximized),
                                        ("close", "Закрыть", window.close)):
            button = WindowControlButton(kind)
            button.setToolTip(tooltip)
            button.clicked.connect(callback)
            row.addWidget(button, 0, Qt.AlignVCenter)

    def set_status(self, text: str) -> None:
        low = text.casefold()
        state = "error" if ("ошиб" in low or "сбой" in low) else ("ready" if low.startswith("готов") else "busy")
        self.status.setText("●  " + text.upper())
        if self.status.property("state") != state:
            self.status.setProperty("state", state)
            self.status.style().unpolish(self.status)
            self.status.style().polish(self.status)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and not self.window.isMaximized():
            self._drag_offset = event.globalPos() - self.window.frameGeometry().topLeft()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None and event.buttons() & Qt.LeftButton:
            self.window.move(event.globalPos() - self._drag_offset)
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_offset = None
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        self.window.toggle_maximized()
        super().mouseDoubleClickEvent(event)
