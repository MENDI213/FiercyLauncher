"""Safe file ownership policy for explicit modpack updates.

Only files recorded by the launcher are candidates for replacement/removal.
Locally edited files, untracked user additions and settings are preserved.
"""
from __future__ import annotations

import hashlib
from pathlib import Path, PurePosixPath
from typing import Any

from core.fiercy_pack_manifest import FiercyPackError, normalise_pack_path, _safe_destination


def sha256_path(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_legacy_ownership_registry(
    previous_manifest: dict[str, Any] | None,
    instance_root: str | Path,
) -> dict[str, dict[str, Any]]:
    """Recover ownership for an older install without a managed-file registry.

    A file is adopted only when its current bytes exactly match the SHA-256 from
    the manifest revision recorded by the old install. Player-edited files,
    unrelated additions and path collisions therefore remain unowned. A disabled
    official mod (``name.jar.disabled``) is recognised without re-enabling it.
    """
    if not isinstance(previous_manifest, dict):
        return {}
    source = previous_manifest.get("source", {})
    revision = str(source.get("revision", "")).strip().lower() if isinstance(source, dict) else ""
    entries = previous_manifest.get("files", [])
    if not isinstance(entries, list):
        return {}

    root = Path(instance_root).expanduser().resolve()
    recovered: dict[str, dict[str, Any]] = {}
    for item in entries:
        if not isinstance(item, dict):
            continue
        try:
            relative = normalise_pack_path(str(item.get("path", "")))
            expected_sha = str(item.get("sha256", "")).strip().lower()
            size = int(item.get("size", -1))
            if len(expected_sha) != 64 or size < 0:
                continue
            target = _safe_destination(root, relative)
            candidate = target
            if not candidate.is_file():
                parts = PurePosixPath(relative)
                if (len(parts.parts) > 1 and parts.parts[0].casefold() == "mods"
                        and parts.suffix.casefold() == ".jar"):
                    candidate = _safe_destination(root, relative + ".disabled")
            if not candidate.is_file() or candidate.is_symlink():
                continue
            actual_sha = sha256_path(candidate)
            if actual_sha != expected_sha:
                continue
            recovered[relative] = {
                "sha256": expected_sha,
                "size": size,
                "revision": revision,
            }
        except (OSError, ValueError, TypeError, FiercyPackError):
            # A missing, edited, unsafe, or malformed local file is not adopted.
            continue
    return recovered


def require_fresh_manifest_for_launch(stale_manifest: bool, warning: str = "") -> None:
    """Block a game launch unless the latest pack manifest was verified online.

    The cached manifest remains useful for an explicit offline/manual install,
    but it cannot prove that a mandatory modpack update is not waiting on GitHub.
    """
    if stale_manifest:
        detail = str(warning or "GitHub вернул только сохранённую копию манифеста.").strip()
        raise FiercyPackError(
            "Запуск FiercyZombi заблокирован: не удалось проверить обязательные обновления "
            "сборки на GitHub. Подключись к интернету и повтори запуск.\n\n" + detail
        )


def is_settings_path(relative: str) -> bool:
    pure = PurePosixPath(str(relative))
    if len(pure.parts) > 1:
        return pure.parts[0].casefold() in {"config", "defaultconfigs", "kubejs"}
    return pure.name.casefold() == "options.txt"


def build_pack_update_plan(
    manifest_files: list[dict[str, Any]],
    previous_files: dict[str, dict[str, Any]],
    instance_root: str | Path,
) -> dict[str, Any]:
    """Classify a pack manifest diff without mutating files.

    Return download/update/remove lists, files that should be kept, and a new
    ownership registry. Backups and actual writes are the worker's responsibility.
    """
    root = Path(instance_root).expanduser().resolve()
    entries = {}
    for item in manifest_files:
        relative = normalise_pack_path(str(item["path"]))
        entries[relative] = item
    previous = {}
    for path, record in (previous_files or {}).items():
        if not isinstance(record, dict):
            continue
        try:
            relative = normalise_pack_path(str(path))
        except Exception:
            # A corrupt or hand-edited registry path is not a deletion target.
            continue
        previous[relative] = dict(record)

    downloads: list[dict[str, Any]] = []
    updates: list[dict[str, Any]] = []
    removals: list[str] = []
    preserved: list[str] = []
    unchanged: list[str] = []
    next_files: dict[str, dict[str, Any]] = {}

    previous_exists = bool(previous)
    # Datapacks may contain custom map content. Preserve them on ordinary updates,
    # just like player resource packs and shaders; only install missing defaults.
    protected_user_roots = {"resourcepacks", "shaderpacks", "datapacks"}

    for relative, entry in entries.items():
        destination = root.joinpath(*PurePosixPath(relative).parts)
        old_record = previous.get(relative)
        pure = PurePosixPath(relative)
        settings_file = is_settings_path(relative)
        protected_user_content = len(pure.parts) > 1 and pure.parts[0].casefold() in protected_user_roots
        exists = destination.is_file() and not destination.is_symlink()
        disabled_relative = (
            relative + ".disabled"
            if len(pure.parts) > 1 and pure.parts[0].casefold() == "mods"
            and pure.suffix.casefold() == ".jar" else ""
        )
        disabled_destination = (
            root.joinpath(*PurePosixPath(disabled_relative).parts) if disabled_relative else None
        )
        disabled_exists = bool(
            disabled_destination is not None
            and disabled_destination.is_file()
            and not disabled_destination.is_symlink()
        )

        # Preserve a player's disabled state across an official mod update.
        # A user-disabled JAR lives as `name.jar.disabled`, while the ownership
        # registry intentionally continues to track the canonical `.jar` path.
        if not exists and disabled_exists:
            if not old_record:
                # A disabled but untracked file is a user addition. Do not add a
                # second active copy just because the upstream pack has that name.
                preserved.append(relative)
                continue
            old_sha = str(old_record.get("sha256") or "").lower()
            try:
                disabled_sha = sha256_path(disabled_destination)
            except OSError:
                preserved.append(relative)
                next_files[relative] = old_record
                continue
            if not old_sha or disabled_sha != old_sha:
                # The player edited the disabled JAR. Keep the edit and its state.
                preserved.append(relative)
                next_files[relative] = old_record
                continue
            new_sha = str(entry["sha256"]).lower()
            if disabled_sha == new_sha:
                unchanged.append(relative)
                next_files[relative] = {"sha256": new_sha, "size": int(entry["size"])}
            else:
                disabled_update = dict(entry)
                disabled_update["_fiercy_disabled"] = True
                updates.append(disabled_update)
                next_files[relative] = {"sha256": new_sha, "size": int(entry["size"])}
            continue

        # A registered settings file is player-owned after installation. Keep
        # even its absence during routine updates: only the explicit Reset
        # action is allowed to recreate it. New settings paths introduced by a
        # later pack revision are also left alone until Reset; the game/mod can
        # create its own defaults on first launch.
        if settings_file and previous_exists:
            preserved.append(relative)
            if old_record:
                next_files[relative] = old_record
            continue

        # Resource packs and shaders belong to the player. They are installed
        # on first install/migration when missing, but are never updated or
        # removed by a later modpack release, even if the repository tracks them.
        if protected_user_content and previous_exists:
            preserved.append(relative)
            if old_record:
                next_files[relative] = old_record
            continue

        if not exists:
            downloads.append(entry)
            next_files[relative] = {
                "sha256": str(entry["sha256"]),
                "size": int(entry["size"]),
            }
            continue

        if settings_file or protected_user_content:
            # First install: deploy repository defaults only when the target is
            # absent. If the player already has a file, preserve it and do not
            # claim ownership of their version.
            preserved.append(relative)
            if old_record:
                next_files[relative] = old_record
            continue

        if not old_record:
            # Existing but untracked means user-owned. Never adopt it implicitly.
            preserved.append(relative)
            continue

        old_sha = str(old_record.get("sha256") or "").lower()
        if not old_sha:
            preserved.append(relative)
            next_files[relative] = old_record
            continue

        try:
            local_sha = sha256_path(destination)
        except OSError:
            downloads.append(entry)
            next_files[relative] = {
                "sha256": str(entry["sha256"]),
                "size": int(entry["size"]),
            }
            continue

        if local_sha != old_sha:
            # The player changed the official file. Preserve it and retain the
            # original baseline, so future updates also recognise the edit.
            preserved.append(relative)
            next_files[relative] = old_record
        elif local_sha == str(entry["sha256"]).lower():
            unchanged.append(relative)
            next_files[relative] = {
                "sha256": str(entry["sha256"]),
                "size": int(entry["size"]),
            }
        else:
            updates.append(entry)
            next_files[relative] = {
                "sha256": str(entry["sha256"]),
                "size": int(entry["size"]),
            }

    # Files removed from the upstream manifest are removed only when they are
    # still byte-for-byte identical to the last launcher-managed version.
    for relative, old_record in previous.items():
        if relative in entries:
            continue
        destination = root.joinpath(*PurePosixPath(relative).parts)
        if not destination.is_file() or destination.is_symlink():
            pure = PurePosixPath(relative)
            disabled_relative = (
                relative + ".disabled"
                if len(pure.parts) > 1 and pure.parts[0].casefold() == "mods"
                and pure.suffix.casefold() == ".jar" else ""
            )
            disabled_destination = (
                root.joinpath(*PurePosixPath(disabled_relative).parts) if disabled_relative else None
            )
            if disabled_destination is not None and disabled_destination.is_file() and not disabled_destination.is_symlink():
                # The player explicitly disabled this mod. Even if it leaves
                # the upstream manifest, do not delete the disabled file.
                preserved.append(relative)
            continue
        pure = PurePosixPath(relative)
        if is_settings_path(relative) or (len(pure.parts) > 1 and pure.parts[0].casefold() in protected_user_roots):
            # The explicit settings reset is the only operation allowed to
            # remove obsolete settings. Texture packs and shaders are never
            # removed by a modpack update.
            preserved.append(relative)
            next_files[relative] = old_record
            continue
        old_sha = str(old_record.get("sha256") or "").lower()
        if not old_sha:
            preserved.append(relative)
            continue
        try:
            local_sha = sha256_path(destination)
        except OSError:
            preserved.append(relative)
            continue
        if local_sha == old_sha:
            removals.append(relative)
        else:
            # It is no longer official and has been edited by the player. Drop
            # ownership so a future update can never delete it automatically.
            preserved.append(relative)

    # The mods directory is authoritative: unlike settings and resource packs,
    # its complete contents must match the current GitHub manifest on every sync.
    # Do not use the ownership registry to preserve unknown, edited or disabled
    # JARs here; that old behaviour allowed stale mods to survive indefinitely.
    manifest_mods = {
        relative: entry
        for relative, entry in entries.items()
        if relative.casefold().startswith("mods/") and relative.casefold().endswith(".jar")
    }
    def is_mod_binary(path: str) -> bool:
        lowered = str(path).casefold()
        return lowered.startswith("mods/") and (
            lowered.endswith(".jar") or lowered.endswith(".jar.disabled")
        )

    downloads[:] = [item for item in downloads if not is_mod_binary(item["path"])]
    updates[:] = [item for item in updates if not is_mod_binary(item["path"])]
    preserved[:] = [path for path in preserved if not is_mod_binary(path)]
    unchanged[:] = [path for path in unchanged if not is_mod_binary(path)]
    for path in list(next_files):
        if is_mod_binary(path):
            next_files.pop(path, None)

    # Every manifest JAR is checked by its actual SHA-256, regardless of the
    # previous registry or local edits. Changed files are replaced from GitHub.
    for relative, entry in manifest_mods.items():
        target = _safe_destination(root, relative)
        disabled_relative = relative + ".disabled"
        disabled_target = _safe_destination(root, disabled_relative)
        if disabled_target.is_file() and not disabled_target.is_symlink():
            disabled_sha = sha256_path(disabled_target)
            previous[disabled_relative] = {"sha256": disabled_sha}
            if disabled_relative not in removals:
                removals.append(disabled_relative)

        if not target.is_file() or target.is_symlink():
            downloads.append(entry)
        elif sha256_path(target) != str(entry["sha256"]).lower():
            updates.append(entry)
        else:
            unchanged.append(relative)
        next_files[relative] = {
            "sha256": str(entry["sha256"]).lower(),
            "size": int(entry["size"]),
        }

    # Also discover JARs that were never recorded by an older launcher. Any
    # local JAR (including .jar.disabled) absent from GitHub is an extra mod.
    mods_root = root / "mods"
    if mods_root.is_dir() and not mods_root.is_symlink():
        for candidate in mods_root.rglob("*"):
            if candidate.is_symlink() or not candidate.is_file():
                continue
            relative = candidate.relative_to(root).as_posix()
            lowered = relative.casefold()
            if not (lowered.endswith(".jar") or lowered.endswith(".jar.disabled")):
                continue
            canonical = relative[:-9] if lowered.endswith(".jar.disabled") else relative
            if canonical in manifest_mods:
                continue
            actual_sha = sha256_path(candidate)
            previous[relative] = {"sha256": actual_sha}
            if relative not in removals:
                removals.append(relative)
            next_files.pop(relative, None)

    return {
        "downloads": downloads,
        "updates": updates,
        "removals": removals,
        "preserved": preserved,
        "unchanged": unchanged,
        "next_files": next_files,
    }


def build_settings_reset_state(
    existing_state: dict[str, Any],
    next_files: dict[str, dict[str, Any]],
    settings_manifest_revision: str,
    reset_timestamp: str,
) -> dict[str, Any]:
    """Record a settings-only reset without marking the whole pack updated.

    The global ``manifest_revision`` describes installed mods/TACZ too. Advancing
    it during a settings reset would make the next explicit content-update check
    incorrectly skip changed official binaries.
    """
    result = dict(existing_state or {})
    result.update({
        "schema_version": 3,
        "settings_manifest_revision": str(settings_manifest_revision),
        "settings_reset_at": str(reset_timestamp),
        "installation_mode": "managed-updates",
        "files": dict(next_files),
    })
    return result
