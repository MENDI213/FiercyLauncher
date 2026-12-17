"""Карточка игрового сервера: онлайн, адрес, копирование."""
from __future__ import annotations

import logging

from PyQt5.QtCore import QTimer, Qt
from PyQt5.QtWidgets import QApplication, QHBoxLayout, QLabel, QVBoxLayout

from config.server_config import format_address, server_info
from core.server_status import ServerStatusWorker
from widgets.buttons import Chip, IconButton
from widgets.cards import Card
from widgets.icons import icon_pixmap
from styles import theme_state as theme

log = logging.getLogger("fiercy.ui.server")


class ServerCard(Card):
    def __init__(self, notify, remote_provider=None, parent=None):
        super().__init__(parent)
        self._notify = notify
        self._remote = remote_provider or (lambda: {})
        self._worker = None
        self._info = server_info()
        box = QVBoxLayout(self)
        box.setContentsMargins(18, 14, 14, 14)
        box.setSpacing(8)
        head = QHBoxLayout()
        head.setSpacing(8)
        self.title = QLabel(self._info["name"])
        self.title.setObjectName("CardTitle")
        head.addWidget(self.title, 1)
        self.state = Chip("…", "neutral")
        head.addWidget(self.state)
        refresh = IconButton("refresh", 32, "Обновить")
        refresh.clicked.connect(self.refresh)
        head.addWidget(refresh)
        box.addLayout(head)
        self.players = QLabel("—")
        self.players.setObjectName("HeroTitle")
        self.players.setStyleSheet("font-size: 20pt;")
        box.addWidget(self.players)
        self.detail = QLabel("")
        self.detail.setObjectName("Muted")
        self.detail.setWordWrap(True)
        box.addWidget(self.detail)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.address = QLabel("")
        self.address.setObjectName("StatusText")
        self.address.setTextInteractionFlags(Qt.TextSelectableByMouse)
        row.addWidget(self.address, 1)
        self.copy_button = IconButton("link", 36, "Скопировать адрес")
        self.copy_button.clicked.connect(self._copy_public)
        row.addWidget(self.copy_button)
        self.admin_button = IconButton("shield", 36, "Скопировать прямой IP (админ)")
        self.admin_button.clicked.connect(self._copy_admin)
        row.addWidget(self.admin_button)
        box.addLayout(row)
        self._timer = QTimer(self)
        self._timer.setInterval(30000)
        self._timer.timeout.connect(self.refresh)
        self._apply_info()

    def showEvent(self, e):
        super().showEvent(e)
        self.refresh()
        self._timer.start()

    def hideEvent(self, e):
        self._timer.stop()
        super().hideEvent(e)

    def _apply_info(self) -> None:
        self._info = server_info(self._remote())
        info = self._info
        self.title.setText(info["name"])
        self.admin_button.setVisible(bool(info["admin"]))
        if info["enabled"]:
            self.address.setText(format_address(info["host"], info["port"]))
            self.copy_button.setEnabled(True)
        else:
            self.address.setText(info["closed_message"])
            self.copy_button.setEnabled(False)

    def _copy_public(self) -> None:
        if self._info["enabled"]:
            QApplication.clipboard().setText(format_address(self._info["host"], self._info["port"]))
            self._notify("Адрес скопирован", "Вставь его в Minecraft: Сетевая игра → Добавить сервер.", "success", 3200)

    def _copy_admin(self) -> None:
        admin = self._info["admin"]
        if admin:
            QApplication.clipboard().setText(format_address(*admin))
            self._notify("Прямой IP скопирован", "Для администраторов. Не публикуй его.", "info", 3200)

    def refresh(self) -> None:
        self._apply_info()
        info = self._info
        if self._worker is not None:
            try:
                if self._worker.isRunning():
                    return
            except RuntimeError:
                self._worker = None
        if not info["enabled"] and not info["admin"]:
            self._set_offline("Закрыт")
            return
        host, port = (info["host"], info["port"]) if info["enabled"] else info["admin"]
        self._worker = ServerStatusWorker(host, port, self)
        self._worker.loaded.connect(self._loaded)
        self._worker.failed.connect(lambda _m: self._set_offline("Оффлайн" if info["enabled"] else "Закрыт"))
        worker = self._worker
        worker.finished.connect(lambda w=worker: (setattr(self, "_worker", None) if self._worker is w else None, w.deleteLater()))
        worker.start()

    def _loaded(self, data: dict) -> None:
        self.state.setText("Закрыт" if not self._info["enabled"] else "Онлайн")
        self.state.set_tone("warning" if not self._info["enabled"] else "success")
        self.players.setText(f"{data['online']} / {data['max']} игроков")
        extra = [x for x in (data.get("version"), f"{data['latency']} мс") if x]
        self.detail.setText("  ·  ".join(extra))

    def _set_offline(self, label: str) -> None:
        self.state.setText(label)
        self.state.set_tone("danger" if label == "Оффлайн" else "warning")
        self.players.setText("—")
        self.detail.setText(self._info["closed_message"] if label == "Закрыт" else "Не удаётся подключиться.")
