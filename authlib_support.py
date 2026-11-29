from __future__ import annotations
import logging
from pathlib import Path
import requests

log = logging.getLogger("fiercy.authlib")

AUTHLIB_URL = "https://authlib-injector.yushi.moe/artifact/56/authlib-injector-1.2.8.jar"

def ensure_authlib_injector(game_root: str | Path) -> Path:
    root = Path(game_root).expanduser().resolve()
    target = root / ".fiercy" / "authlib-injector.jar"
    if target.is_file() and target.stat().st_size > 1024:
        with target.open("rb") as f:
            if f.read(2) == b"PK":
                return target
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    with requests.get(AUTHLIB_URL, timeout=(10, 120), stream=True, headers={"User-Agent": "FiercyLauncher"}) as r:
        r.raise_for_status()
        with tmp.open("wb") as f:
            for chunk in r.iter_content(65536):
                if chunk:
                    f.write(chunk)
    if tmp.stat().st_size < 1024:
        tmp.unlink(missing_ok=True)
        raise ValueError("authlib-injector.jar пустой")
    with tmp.open("rb") as f:
        if f.read(2) != b"PK":
            tmp.unlink(missing_ok=True)
            raise ValueError("скачанный файл не JAR")
    tmp.replace(target)
    log.info("authlib-injector готов: %s", target)
    return target

def authlib_jvm_arguments(jar_path: str | Path, auth_server: str | None = None) -> list[str]:
    arg = "-javaagent:" + str(Path(jar_path).resolve())
    if auth_server:
        arg += "=" + auth_server
    return [arg, "-Dauthlibinjector.profileKey=disabled"]
