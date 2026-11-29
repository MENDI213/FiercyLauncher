"""Скачивание authlib-injector и JVM-аргументы для офлайн-режима без ошибки 401."""
from __future__ import annotations

import logging
from pathlib import Path

import requests

log = logging.getLogger("fiercy.authlib")

# GitHub отдаёт последний релиз через redirect — requests последует за ним.
AUTHLIB_DOWNLOAD_URL = (
    "https://github.com/yushijinhun/authlib-injector/releases/latest/download/authlib-injector.jar"
)
USER_AGENT = "FiercyLauncher/1.0 (+https://github.com/MENDI213/FiercyLauncher)"


def ensure_authlib_injector(game_root: str | Path) -> Path:
    """Скачивает authlib-injector.jar в <game_root>/.fiercy/ и возвращает путь.

    Если файл уже есть и это настоящий JAR (ZIP), повторно не качаем.
    """
    root = Path(game_root).expanduser().resolve()
    target = root / ".fiercy" / "authlib-injector.jar"

    if target.is_file() and target.stat().st_size > 1024:
        try:
            with target.open("rb") as handle:
                if handle.read(2) == b"PK":
                    return target
        except OSError:
            pass

    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    try:
        with requests.get(
            AUTHLIB_DOWNLOAD_URL,
            timeout=(10, 120),
            stream=True,
            allow_redirects=True,
            headers={"User-Agent": USER_AGENT},
        ) as response:
            response.raise_for_status()
            with tmp.open("wb") as handle:
                for chunk in response.iter_content(64 * 1024):
                    if chunk:
                        handle.write(chunk)
        if not tmp.is_file() or tmp.stat().st_size < 1024:
            raise ValueError("authlib-injector.jar скачался пустым")
        with tmp.open("rb") as handle:
            if handle.read(2) != b"PK":
                raise ValueError("скачанный файл не является JAR (ZIP)")
        tmp.replace(target)
        log.info("authlib-injector готов: %s", target)
        return target
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def authlib_jvm_arguments(jar_path: str | Path, auth_server: str | None = None) -> list[str]:
    """JVM-аргументы: javaagent + отключение запроса profile key pair (ошибка 401).

    auth_server=None — чистый офлайн-режим (как в TLauncher).
    auth_server="littleskin.cn" — если хочешь общий сторонний auth-сервер.
    """
    argument = "-javaagent:" + str(Path(jar_path).resolve())
    if auth_server:
        argument += "=" + str(auth_server).strip()
    return [argument, "-Dauthlibinjector.profileKey=disabled"]