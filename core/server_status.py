"""Статус Minecraft-сервера по протоколу Server List Ping (без сторонних библиотек)."""
from __future__ import annotations

import json
import socket
import struct
import time

from PyQt5.QtCore import QThread, pyqtSignal

MAX_RESPONSE = 128 * 1024


class StatusError(RuntimeError):
    pass


def _varint(value: int) -> bytes:
    out = bytearray()
    value &= 0xFFFFFFFF
    while True:
        part = value & 0x7F
        value >>= 7
        out.append(part | (0x80 if value else 0))
        if not value:
            return bytes(out)


def _read_varint(sock: socket.socket) -> int:
    result = 0
    for shift in range(0, 35, 7):
        chunk = sock.recv(1)
        if not chunk:
            raise StatusError("Сервер закрыл соединение.")
        byte = chunk[0]
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result
    raise StatusError("Некорректный ответ сервера.")


def _recv_exact(sock: socket.socket, size: int) -> bytes:
    data = bytearray()
    while len(data) < size:
        chunk = sock.recv(min(8192, size - len(data)))
        if not chunk:
            raise StatusError("Ответ сервера оборван.")
        data += chunk
    return bytes(data)


def _motd(description) -> str:
    if isinstance(description, str):
        return description
    if isinstance(description, dict):
        parts = [str(description.get("text", ""))]
        parts += [_motd(extra) for extra in description.get("extra", []) if isinstance(extra, (dict, str))]
        return "".join(parts)
    return ""


def ping(host: str, port: int, timeout: float = 4.0) -> dict:
    host = str(host).strip()
    if not host or len(host) > 253 or not 1 <= int(port) <= 65535:
        raise StatusError("Некорректный адрес сервера.")
    started = time.monotonic()
    try:
        sock = socket.create_connection((host, int(port)), timeout=timeout)
    except OSError:
        raise StatusError("Сервер недоступен.") from None
    with sock:
        sock.settimeout(timeout)
        encoded = host.encode("utf-8")
        handshake = _varint(0) + _varint(767) + _varint(len(encoded)) + encoded + struct.pack(">H", int(port)) + _varint(1)
        sock.sendall(_varint(len(handshake)) + handshake + _varint(1) + _varint(0))
        length = _read_varint(sock)
        if not 0 < length <= MAX_RESPONSE:
            raise StatusError("Слишком большой ответ сервера.")
        payload = _recv_exact(sock, length)
    latency = int((time.monotonic() - started) * 1000)
    # пакет: varint id, varint длина строки, JSON
    index = 0

    def take_varint() -> int:
        nonlocal index
        value = 0
        for shift in range(0, 35, 7):
            byte = payload[index]
            index += 1
            value |= (byte & 0x7F) << shift
            if not byte & 0x80:
                return value
        raise StatusError("Некорректный пакет.")

    try:
        if take_varint() != 0:
            raise StatusError("Неожиданный пакет.")
        text_len = take_varint()
        data = json.loads(payload[index:index + text_len].decode("utf-8", errors="replace"))
    except (IndexError, ValueError):
        raise StatusError("Не удалось разобрать ответ сервера.") from None
    players = data.get("players") if isinstance(data.get("players"), dict) else {}
    version = data.get("version") if isinstance(data.get("version"), dict) else {}
    return {"online": int(players.get("online", 0) or 0), "max": int(players.get("max", 0) or 0),
            "version": str(version.get("name", ""))[:40], "motd": _motd(data.get("description"))[:120],
            "latency": latency}


class ServerStatusWorker(QThread):
    loaded = pyqtSignal(dict)
    failed = pyqtSignal(str)

    def __init__(self, host: str, port: int, parent=None):
        super().__init__(parent)
        self.host, self.port = host, port

    def run(self):
        try:
            self.loaded.emit(ping(self.host, self.port))
        except Exception as exc:
            self.failed.emit(str(exc))
