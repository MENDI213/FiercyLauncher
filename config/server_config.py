"""Конфигурация игрового сервера: публичный адрес (домен) и админский прямой IP."""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path

log = logging.getLogger("fiercy.server")
_HOST_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")


def _load(name: str) -> dict:
    try:
        from utils.resources import app_root
        data = json.loads((app_root() / "config" / name).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _split(address: str, default_port: int = 25565) -> tuple[str, int] | None:
    text = str(address or "").strip()
    host, _, port = text.partition(":")
    if not _HOST_RE.match(host or ""):
        return None
    try:
        number = int(port) if port else default_port
    except ValueError:
        return None
    return (host, number) if 1 <= number <= 65535 else None


def server_info(remote: dict | None = None) -> dict:
    """Итоговые параметры. `remote` — блок "server" из удалённого launcher.json (имеет приоритет)."""
    base = _load("server.json")
    remote = remote if isinstance(remote, dict) else {}
    merged = {**base, **{k: v for k, v in remote.items() if k in {"name", "host", "port", "enabled", "closed_message"}}}
    parsed = _split(f"{merged.get('host', '')}:{merged.get('port', 25565)}")
    admin = _split(_load("server.local.json").get("admin_address", ""))
    return {"name": str(merged.get("name", "FiercyCity"))[:40],
            "host": parsed[0] if parsed else "", "port": parsed[1] if parsed else 25565,
            "enabled": bool(merged.get("enabled", True)) and parsed is not None,
            "closed_message": str(merged.get("closed_message", "Сервер закрыт для игроков."))[:120],
            "admin": admin}


def format_address(host: str, port: int) -> str:
    return host if port == 25565 else f"{host}:{port}"
