"""Pure FiercyZombi manifest and path validation helpers (no Qt dependency)."""
from __future__ import annotations
import re
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import quote

PACK_OWNER = "MENDI213"
PACK_REPO = "FiercyZombi"
PACK_BRANCH = "main"
PACK_ID = "fiercyzombi"
PACK_NAME = "FiercyZombi"
PACK_MANIFEST_NAME = "fiercy-manifest.json"
PACK_RELEASE_TAG = "fiercyzombi-assets"
PACK_DEFAULT_MINECRAFT = "1.21.1"
PACK_DEFAULT_LOADER = "neoforge"
PACK_DEFAULT_LOADER_VERSION = "21.1.268"
from services.remote_sources import remote_url

PACK_REPOSITORY_URL = remote_url("fiercyzombi_repository", f"https://github.com/{PACK_OWNER}/{PACK_REPO}")
PACK_MANIFEST_URL = remote_url(
    "fiercyzombi_manifest",
    f"https://raw.githubusercontent.com/{PACK_OWNER}/{PACK_REPO}/{PACK_BRANCH}/{PACK_MANIFEST_NAME}",
)
PACK_RAW_PREFIX = remote_url(
    "fiercyzombi_files_base",
    f"https://raw.githubusercontent.com/{PACK_OWNER}/{PACK_REPO}/",
)
MANAGED_ROOTS = frozenset({
    "mods", "config", "defaultconfigs", "kubejs", "tacz",
    "resourcepacks", "shaderpacks", "datapacks",
})
# A small, explicit allow-list of game option files that live beside the
# managed directories in a Minecraft instance. In particular, options.txt
# must be distributable by the pack without opening the whole instance root.
MANAGED_ROOT_FILES = frozenset({"options.txt"})
MAX_MANIFEST_FILES = 20_000
MAX_FILE_SIZE = 2 * 1024 * 1024 * 1024
CHUNK_SIZE = 1024 * 1024


class FiercyPackError(RuntimeError):
    """Invalid Fiercy pack manifest or unsafe/unavailable pack file."""


def normalise_pack_path(value: str) -> str:
    """Validate a repository path and return its canonical POSIX form."""
    raw = str(value or "")
    if not raw or "\\" in raw or "\x00" in raw:
        raise FiercyPackError(f"Некорректный путь файла сборки: {raw!r}")
    pure = PurePosixPath(raw)
    if pure.is_absolute() or any(part in {"", ".", ".."} for part in pure.parts):
        raise FiercyPackError(f"Недопустимый путь файла сборки: {raw!r}")
    root_file = len(pure.parts) == 1 and pure.name.casefold() in MANAGED_ROOT_FILES
    managed_directory = len(pure.parts) >= 2 and pure.parts[0].casefold() in MANAGED_ROOTS
    if not (root_file or managed_directory):
        raise FiercyPackError(
            f"Файл {raw!r} находится вне управляемых файлов и папок сборки. "
            f"Разрешены папки: {', '.join(sorted(MANAGED_ROOTS))}; "
            f"корневые файлы: {', '.join(sorted(MANAGED_ROOT_FILES))}."
        )
    if pure.name.casefold() in {".gitkeep", ".ds_store", "thumbs.db"}:
        raise FiercyPackError(f"Служебный файл не должен входить в манифест: {raw}")
    if pure.name.casefold().endswith(".pw.toml"):
        raise FiercyPackError(
            f"{raw} — метаданные Packwiz, а не игровой файл. Для этой версии FiercyZombi "
            "в репозитории должны находиться сами файлы модов (.jar) либо отдельная Packwiz-сборка."
        )
    return pure.as_posix()


def is_settings_pack_path(value: str) -> bool:
    """Whether a validated pack path is restored by the settings-reset button."""
    relative = normalise_pack_path(value)
    pure = PurePosixPath(relative)
    if len(pure.parts) > 1:
        return pure.parts[0].casefold() in {"config", "defaultconfigs", "kubejs"}
    return pure.name.casefold() in MANAGED_ROOT_FILES


def validate_pack_manifest(payload: Any) -> dict[str, Any]:
    """Validate the schema and derive immutable, trusted raw-file URLs."""
    if not isinstance(payload, dict) or payload.get("schema_version") != 1:
        raise FiercyPackError("Неизвестный формат fiercy-manifest.json (ожидается schema_version=1).")
    pack = payload.get("pack")
    source = payload.get("source")
    files = payload.get("files")
    if not isinstance(pack, dict) or not isinstance(source, dict) or not isinstance(files, list):
        raise FiercyPackError("Манифест сборки имеет неверную структуру.")
    if not files:
        raise FiercyPackError("Манифест FiercyZombi пуст. Существующие файлы сборки не будут удалены.")
    if str(pack.get("id", "")).casefold() != PACK_ID:
        raise FiercyPackError("Этот манифест принадлежит другой сборке, а не FiercyZombi.")
    name = str(pack.get("name") or PACK_NAME).strip()[:80]
    version = str(pack.get("version") or "").strip()
    minecraft_version = str(pack.get("minecraft_version") or "").strip()
    loader = str(pack.get("loader") or "").strip().lower()
    loader_version = str(pack.get("loader_version") or "").strip()
    if not version or len(version) > 48:
        raise FiercyPackError("В fiercy-pack.json не указана корректная версия сборки.")
    if minecraft_version != PACK_DEFAULT_MINECRAFT or loader != PACK_DEFAULT_LOADER:
        raise FiercyPackError(
            f"FiercyZombi сейчас настроена на Minecraft {PACK_DEFAULT_MINECRAFT} NeoForge. "
            f"В манифесте указано: Minecraft {minecraft_version or '?'} / {loader or '?'}.")
    if not re.fullmatch(r"21\.1\.[0-9]+", loader_version):
        raise FiercyPackError("Для FiercyZombi указан некорректный NeoForge version (ожидается 21.1.x).")
    if not re.fullmatch(r"[A-Za-z0-9._ -]{1,80}", name):
        raise FiercyPackError("Название сборки содержит недопустимые символы.")
    revision = str(source.get("revision") or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{40,64}", revision):
        raise FiercyPackError("В манифесте отсутствует корректный commit SHA GitHub.")
    release_tag = str(source.get("release_tag") or "").strip()
    expected_release_tag = PACK_RELEASE_TAG
    if release_tag and release_tag != expected_release_tag:
        raise FiercyPackError("Release tag не соответствует commit SHA манифеста.")
    if len(files) > MAX_MANIFEST_FILES:
        raise FiercyPackError(f"В сборке слишком много файлов: {len(files)}.")

    clean_files: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, item in enumerate(files):
        if not isinstance(item, dict):
            raise FiercyPackError(f"Файл №{index + 1} в манифесте имеет неверный формат.")
        path = normalise_pack_path(str(item.get("path") or ""))
        folded = path.casefold()
        if folded in seen:
            raise FiercyPackError(f"В манифесте повторяется путь: {path}")
        seen.add(folded)
        sha256 = str(item.get("sha256") or "").strip().lower()
        if not re.fullmatch(r"[0-9a-f]{64}", sha256):
            raise FiercyPackError(f"Для {path} отсутствует корректный SHA-256.")
        if isinstance(item.get("size"), bool):
            raise FiercyPackError(f"Для {path} указан недопустимый размер файла.")
        try:
            size = int(item.get("size", -1))
        except (TypeError, ValueError):
            size = -1
        if size < 0 or size > MAX_FILE_SIZE:
            raise FiercyPackError(f"Для {path} указан недопустимый размер файла.")
        # Never trust a URL supplied by the manifest. Build every URL from the
        # known repository and immutable commit/release identifier.
        delivery = str(item.get("delivery") or "raw").strip().lower()
        if delivery == "release_asset":
            asset_name = str(item.get("asset_name") or "").strip().lower()
            if not release_tag or asset_name != f"{sha256}.bin":
                raise FiercyPackError(f"Для большого файла {path} указан недоверенный Release asset.")
            url = (f"https://github.com/{PACK_OWNER}/{PACK_REPO}/releases/download/"
                   f"{release_tag}/{asset_name}")
        elif delivery == "raw":
            encoded_path = quote(path, safe="/")
            url = f"{PACK_RAW_PREFIX}{revision}/{encoded_path}"
        else:
            raise FiercyPackError(f"Для {path} указан неизвестный способ доставки: {delivery}.")
        clean_files.append({"path": path, "sha256": sha256, "size": size, "url": url, "delivery": delivery})

    clean_files.sort(key=lambda entry: entry["path"].casefold())
    return {
        "schema_version": 1,
        "pack": {
            "id": PACK_ID,
            "name": name,
            "version": version,
            "description": str(pack.get("description") or "")[:1200],
            "minecraft_version": minecraft_version,
            "loader": loader,
            "loader_version": loader_version,
            "java_major": int(pack.get("java_major", 21) or 21),
            "recommended_ram_gb": max(2, min(32, int(pack.get("recommended_ram_gb", 8) or 8))),
        },
        "source": {
            "owner": PACK_OWNER,
            "repo": PACK_REPO,
            "branch": PACK_BRANCH,
            "revision": revision,
            "release_tag": release_tag,
        },
        "files": clean_files,
        "generated_at": str(payload.get("generated_at") or ""),
    }



def sha256_file(path):
    import hashlib
    file_hash = hashlib.sha256()
    with path.open("rb") as source:
        while True:
            chunk = source.read(1024 * 1024)
            if not chunk:
                break
            file_hash.update(chunk)
    return file_hash.hexdigest()


def _atomic_json_write(path, payload):
    import json
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".fiercy-tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def _load_managed_state(path):
    import json
    import logging
    logger = logging.getLogger("fiercy.pack")
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        files = payload.get("files", {}) if isinstance(payload, dict) else {}
        return {str(key): dict(value) for key, value in files.items() if isinstance(value, dict)}
    except (OSError, UnicodeError, json.JSONDecodeError, AttributeError, TypeError):
        backup = path.with_suffix(path.suffix + ".corrupt")
        try:
            path.replace(backup)
        except OSError:
            pass
        logger.warning("Повреждён локальный реестр FiercyZombi; создан новый.")
        return {}


def _safe_destination(base, relative):
    root_name = normalise_pack_path(relative)
    root = base.expanduser().resolve()
    target = root.joinpath(*PurePosixPath(root_name).parts)
    cursor = root
    for part in PurePosixPath(root_name).parts[:-1]:
        cursor = cursor / part
        if cursor.exists() and (cursor.is_symlink() or getattr(cursor, "is_junction", lambda: False)()):
            raise FiercyPackError(f"Нельзя устанавливать файлы через ссылку или junction: {root_name}")
    if target.exists() and (target.is_symlink() or getattr(target, "is_junction", lambda: False)()):
        raise FiercyPackError(f"Нельзя заменять ссылку или junction: {root_name}")
    resolved = target.resolve()
    if resolved != root and root not in resolved.parents:
        raise FiercyPackError(
            f"Путь файла выходит за пределы профиля: {root_name}. "
            f"Профиль: {root} · фактический путь: {resolved}. "
            "Проверь, нет ли символической ссылки или junction в родительской папке."
        )
    return target
