"""Чтение иконки мода из JAR без загрузки классов (вызывается из фонового потока)."""
from __future__ import annotations

import json
import re
import zipfile

from utils.image_utils import strip_invalid_png_profiles

_DEFAULT = ("icon.png", "logo.png", "assets/icon.png", "META-INF/icon.png", "icon.jpg", "logo.jpg", "icon.webp")


def read_mod_icon_bytes(path: str) -> bytes | None:
    try:
        with zipfile.ZipFile(path, "r") as archive:
            names = set(archive.namelist())
            candidates = list(_DEFAULT)
            if "fabric.mod.json" in names:
                try:
                    icon = json.loads(archive.read("fabric.mod.json").decode("utf-8")).get("icon", "")
                    if isinstance(icon, dict):
                        icon = next(iter(icon.values()), "")
                    if isinstance(icon, str) and icon.strip():
                        candidates.insert(0, icon.strip().lstrip("/"))
                except Exception:
                    pass
            for meta in ("META-INF/mods.toml", "META-INF/neoforge.mods.toml"):
                if meta in names:
                    try:
                        text = archive.read(meta).decode("utf-8", errors="ignore")
                        match = re.search(r'(?im)^\s*logoFile\s*=\s*["\']([^"\']+)["\']', text)
                        if match:
                            candidates.insert(0, match.group(1).strip().lstrip("/"))
                    except Exception:
                        pass
            selected = next((n for n in candidates if n in names), None) or next(
                (n for n in names if n.lower().endswith(("/icon.png", "/logo.png"))), None)
            if not selected or archive.getinfo(selected).file_size > 1024 * 1024:
                return None
            return strip_invalid_png_profiles(archive.read(selected))
    except Exception:
        return None
