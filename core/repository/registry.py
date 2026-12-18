"""Реестр источников каталога. Чтобы добавить новый источник, достаточно описать его здесь
и реализовать воркеры поиска/описания/установки с теми же сигналами, что у Modrinth."""
from __future__ import annotations

from dataclasses import dataclass

from config import api_keys as secrets


@dataclass(frozen=True)
class Source:
    id: str
    label: str
    prefix: str            # префикс project_id, чтобы ID разных каталогов не пересекались
    types: tuple[str, ...]

    def available(self) -> tuple[bool, str]:
        if self.id == "curseforge":
            if secrets.curseforge_proxy() or secrets.curseforge_api_key():
                return True, ""
            return False, "Нужен ключ CurseForge: Настройки → Лаунчер → Источники."
        if self.id == "fiercy":
            return (True, "") if secrets.fiercy_api_base() else (False, "Сайт Fiercy ещё не подключён (API_BASE не задан).")
        return True, ""


SOURCES: dict[str, Source] = {
    "modrinth": Source("modrinth", "Modrinth", "", ("mod", "resourcepack", "shader", "modpack")),
    "curseforge": Source("curseforge", "CurseForge", "cf-", ("mod", "resourcepack", "shader", "modpack")),
    "fiercy": Source("fiercy", "Fiercy", "fy-", ("mod", "resourcepack", "shader", "modpack")),
    "ftb": Source("ftb", "Feed The Beast", "ftb-", ("modpack",)),
}


def source_of(project_id: str, hint: str = "") -> str:
    if hint in SOURCES:
        return hint
    pid = str(project_id or "")
    for src in SOURCES.values():
        if src.prefix and pid.startswith(src.prefix):
            return src.id
    return "modrinth"


def strip_prefix(project_id: str) -> str:
    pid = str(project_id or "")
    for src in SOURCES.values():
        if src.prefix and pid.startswith(src.prefix):
            return pid[len(src.prefix):]
    return pid
