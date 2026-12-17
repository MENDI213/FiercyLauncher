"""Секреты и ключи API. Никогда не хранятся в QSettings и не пишутся в логи.

Порядок поиска ключа CurseForge:
  1. переменная окружения FIERCY_CURSEFORGE_API_KEY
  2. config/secrets.local.json  (в .gitignore, в релиз-архив исходников не попадает)
  3. системное хранилище (Windows Credential Manager через keyring)
Если задан curseforge_proxy (свой сервер на VPS), ключ в клиенте не нужен вообще.
"""
from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path

log = logging.getLogger("fiercy.secrets")
SERVICE = "FiercyLauncher"
_KEY_RE = re.compile(r"^[A-Za-z0-9$./_\-]{16,128}$")


def _local_file() -> Path:
    from utils.resources import app_root
    return app_root() / "config" / "secrets.local.json"


def _read_local() -> dict:
    try:
        data = json.loads(_local_file().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def valid_key(value: str) -> bool:
    return bool(_KEY_RE.fullmatch(str(value or "").strip()))


def curseforge_api_key() -> str:
    for candidate in (os.environ.get("FIERCY_CURSEFORGE_API_KEY", ""), _read_local().get("curseforge_api_key", "")):
        if valid_key(candidate):
            return str(candidate).strip()
    try:
        import keyring
        stored = keyring.get_password(SERVICE, "curseforge_api_key") or ""
        if valid_key(stored):
            return stored.strip()
    except Exception:
        log.debug("keyring недоступен для ключа CurseForge", exc_info=True)
    return ""


def store_curseforge_api_key(value: str) -> bool:
    if not valid_key(value):
        return False
    try:
        import keyring
        keyring.set_password(SERVICE, "curseforge_api_key", value.strip())
        return True
    except Exception:
        log.warning("Не удалось сохранить ключ CurseForge в системное хранилище")
        return False


def curseforge_proxy() -> str:
    value = str(os.environ.get("FIERCY_CURSEFORGE_PROXY") or _read_local().get("curseforge_proxy", "")).strip().rstrip("/")
    return value if value.startswith("https://") else ""


def fiercy_api_base() -> str:
    value = str(os.environ.get("FIERCY_API_BASE") or _read_local().get("fiercy_api_base", "")).strip().rstrip("/")
    return value if value.startswith("https://") else ""


def mask(value: str) -> str:
    value = str(value or "")
    return value[:4] + "…" + value[-2:] if len(value) > 8 else "***"
