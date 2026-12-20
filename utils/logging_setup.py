"""Настройка ротационных логов лаунчера и Minecraft."""
from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path


def user_data_dir() -> Path:
    """Store launcher cache and service data inside the user's selected game root.

    QSettings contains game/directory. Before a location has been selected, use
    the portable folder beside the launcher executable/source tree.
    """
    if getattr(sys, "frozen", False):
        install_dir = Path(sys.executable).resolve().parent
    else:
        install_dir = Path(__file__).resolve().parents[1]
    selected_root = None
    try:
        from PyQt5.QtCore import QSettings
        value = str(QSettings("Fiercy", "FiercyLauncher").value("game/directory", "") or "").strip()
        if value:
            candidate = Path(value).expanduser().resolve()
            if candidate.exists() and candidate.is_dir():
                selected_root = candidate
    except Exception:
        # Logging must remain usable during very early bootstrap and in CLI tools.
        selected_root = None
    root = selected_root / "FiercyLauncherData" if selected_root else install_dir / "FiercyLauncherData"
    root.mkdir(parents=True, exist_ok=True)
    return root


def log_file() -> Path:
    folder = user_data_dir() / "logs"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "launcher.log"


def configure_logging() -> Path:
    path = log_file()
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for existing in list(root.handlers):
        if isinstance(existing, RotatingFileHandler) and getattr(existing, "_fiercy_file_handler", False):
            if Path(existing.baseFilename) != path:
                root.removeHandler(existing)
                existing.close()
    if not any(getattr(handler, "baseFilename", None) == str(path) for handler in root.handlers):
        handler = RotatingFileHandler(path, maxBytes=2_000_000, backupCount=4, encoding="utf-8")
        handler._fiercy_file_handler = True
        handler.setFormatter(logging.Formatter("%(asctime)s | %(levelname)s | %(name)s | %(message)s"))
        root.addHandler(handler)
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    # Параллельные загрузки превышают размер пула — это безвредно, но засоряет лог сотнями строк.
    logging.getLogger("urllib3.connectionpool").setLevel(logging.ERROR)
    return path
