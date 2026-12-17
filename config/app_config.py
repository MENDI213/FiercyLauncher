"""Статическая конфигурация приложения (то, что не хранится в QSettings)."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path

log = logging.getLogger("fiercy.config")

_DISCORD_DEFAULT = {
    "application_id": "",
    "assets": {"large": "fiercy_logo", "minecraft": "minecraft", "fiercyzombi": "fiercyzombi"},
    "buttons": [{"label": "Скачать FiercyLauncher", "url": "https://mendi213.github.io/FiercyLauncher/"}],
}


def load_discord_config() -> dict:
    """Application ID берётся из env FIERCY_DISCORD_APP_ID или config/discord.json."""
    data = dict(_DISCORD_DEFAULT)
    from utils.resources import app_root
    path = app_root() / "config" / "discord.json"
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            data.update({k: v for k, v in loaded.items() if not k.startswith("_")})
    except (OSError, ValueError) as exc:
        log.debug("discord.json недоступен: %s", exc)
    env_id = os.environ.get("FIERCY_DISCORD_APP_ID", "").strip()
    if env_id:
        data["application_id"] = env_id
    data["application_id"] = "".join(ch for ch in str(data.get("application_id", "")) if ch.isdigit())
    return data
