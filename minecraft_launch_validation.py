"""Preflight validation for the Minecraft client JAR and Java classpath.

NeoForge can have a valid version JSON and universal library while its inherited
Minecraft client JAR is absent. In that case ModLauncher reports every mod's
minecraft dependency as [MISSING] and may fail later with NoClassDefFoundError.
"""
from __future__ import annotations

import hashlib
import json
import os
import zipfile
from dataclasses import dataclass
from pathlib import Path


class MinecraftLaunchValidationError(RuntimeError):
    """Raised when the Minecraft client artifact is not safe to launch."""


@dataclass(frozen=True)
class MinecraftClientArtifact:
    path: Path
    sha1: str
    parent_version: str


def _read_version_json(path: Path, label: str) -> dict:
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise MinecraftLaunchValidationError(
            f"Не удалось прочитать version JSON {label}: {path}: {exc}"
        ) from exc
    if not isinstance(payload, dict):
        raise MinecraftLaunchValidationError(f"Некорректный version JSON {label}: {path}")
    return payload


def resolve_minecraft_client_artifact(
    game_root: str | Path, version_id: str,
) -> MinecraftClientArtifact:
    """Resolve the same inherited client-JAR path used by minecraft-launcher-lib."""
    root = Path(game_root).expanduser().resolve()
    version_id = str(version_id or "").strip()
    if not version_id or Path(version_id).name != version_id:
        raise MinecraftLaunchValidationError(f"Некорректный ID версии Minecraft: {version_id!r}")

    profile_path = root / "versions" / version_id / f"{version_id}.json"
    profile = _read_version_json(profile_path, version_id)
    parent_version = str(profile.get("inheritsFrom") or "").strip()
    parent: dict = {}
    if parent_version:
        if Path(parent_version).name != parent_version:
            raise MinecraftLaunchValidationError(
                f"Некорректный inheritsFrom в {version_id}: {parent_version!r}"
            )
        parent_path = root / "versions" / parent_version / f"{parent_version}.json"
        parent = _read_version_json(parent_path, parent_version)

    # get_minecraft_command() first merges inheritsFrom and then uses data['jar']
    # or data['id'] for versions/<id>/<id>.jar. The merged ID is the child ID.
    jar_id = str(profile.get("jar") or parent.get("jar") or version_id).strip()
    if not jar_id or Path(jar_id).name != jar_id:
        raise MinecraftLaunchValidationError(f"Некорректный ID клиентского JAR: {jar_id!r}")

    profile_downloads = profile.get("downloads") if isinstance(profile.get("downloads"), dict) else {}
    parent_downloads = parent.get("downloads") if isinstance(parent.get("downloads"), dict) else {}
    client = profile_downloads.get("client") or parent_downloads.get("client")
    if not isinstance(client, dict):
        raise MinecraftLaunchValidationError(
            f"В version JSON для {version_id} и его родителя нет downloads.client"
        )
    expected_sha1 = str(client.get("sha1") or "").strip().lower()
    if len(expected_sha1) != 40 or any(c not in "0123456789abcdef" for c in expected_sha1):
        raise MinecraftLaunchValidationError(
            f"В version JSON для {version_id} отсутствует корректный SHA-1 клиентского JAR"
        )

    jar_path = root / "versions" / jar_id / f"{jar_id}.jar"
    return MinecraftClientArtifact(jar_path, expected_sha1, parent_version)


def _sha1_file(path: Path) -> str:
    digest = hashlib.sha1()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_minecraft_client_artifact(
    game_root: str | Path, version_id: str,
) -> MinecraftClientArtifact:
    """Verify that the inherited Minecraft client JAR exists and matches Mojang SHA-1."""
    artifact = resolve_minecraft_client_artifact(game_root, version_id)
    if not artifact.path.is_file():
        raise MinecraftLaunchValidationError(
            f"Клиентский JAR не найден: {artifact.path}. "
            "Переустановка version JSON сама по себе не означает, что клиент скачан."
        )
    try:
        actual_sha1 = _sha1_file(artifact.path)
    except OSError as exc:
        raise MinecraftLaunchValidationError(
            f"Не удалось прочитать клиентский JAR {artifact.path}: {exc}"
        ) from exc
    if actual_sha1.lower() != artifact.sha1:
        raise MinecraftLaunchValidationError(
            f"SHA-1 клиентского JAR не совпадает: {artifact.path}; "
            f"ожидался {artifact.sha1}, получен {actual_sha1}. "
            "Файл повреждён или относится к другой версии."
        )
    if not zipfile.is_zipfile(artifact.path):
        raise MinecraftLaunchValidationError(
            f"Клиентский файл не является корректным JAR/ZIP: {artifact.path}"
        )
    return artifact


def verify_launch_classpath(
    command: list[str], client_artifact: MinecraftClientArtifact,
) -> None:
    """Fail before spawning Java if the client JAR or any classpath entry is missing."""
    try:
        classpath_index = next(
            index for index, value in enumerate(command)
            if value in ("-cp", "-classpath")
        )
        classpath_value = command[classpath_index + 1]
    except (StopIteration, IndexError) as exc:
        raise MinecraftLaunchValidationError(
            "minecraft-launcher-lib сформировал команду без аргумента -cp/-classpath"
        ) from exc

    entries = [item for item in classpath_value.split(os.pathsep) if item]
    normalised = {
        os.path.normcase(os.path.abspath(item))
        for item in entries
    }
    expected_client = os.path.normcase(os.path.abspath(client_artifact.path))
    if expected_client not in normalised:
        raise MinecraftLaunchValidationError(
            "Клиентский JAR проверен на диске, но minecraft-launcher-lib не включил его "
            f"в Java classpath: {client_artifact.path}. Проверь NeoForge version JSON."
        )

    missing = [item for item in entries if not Path(item).is_file()]
    if missing:
        preview = "\n".join(f"  • {item}" for item in missing[:8])
        suffix = "" if len(missing) <= 8 else f"\n  …и ещё {len(missing) - 8}"
        raise MinecraftLaunchValidationError(
            f"В Java classpath отсутствует {len(missing)} файл(ов):\n{preview}{suffix}"
        )
