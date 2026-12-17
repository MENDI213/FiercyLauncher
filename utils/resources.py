"""Пути к ресурсам лаунчера (работает и из исходников, и из PyInstaller)."""
from __future__ import annotations

import sys
from pathlib import Path


def app_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parents[1]


def asset(*parts: str) -> Path:
    return app_root().joinpath("assets", *parts)


def content(*parts: str) -> Path:
    return app_root().joinpath("content", *parts)
