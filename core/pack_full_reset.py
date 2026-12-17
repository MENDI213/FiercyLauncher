"""Filesystem-safe FiercyZombi full-reset snapshot, clear and rollback helpers."""
from __future__ import annotations

import os
import shutil
from pathlib import Path

from core.fiercy_pack_manifest import FiercyPackError, MANAGED_ROOTS

# A full reset clears only the core pack directories. Other managed roots may
# contain player-owned maps, datapacks, TACZ payloads, resource packs or shaders.
FULL_RESET_ROOTS = frozenset({"mods", "config", "defaultconfigs", "kubejs"})

FULL_RESET_ROOT_FILES = (
    "options.txt",
    "optionsshaders.txt",
    "optionsof.txt",
    "optionsprofiles.txt",
)


def _is_link_or_junction(path: Path) -> bool:
    return path.is_symlink() or bool(getattr(path, "is_junction", lambda: False)())


def _preflight_instance(instance_dir: Path) -> None:
    """Reject links in managed content so reset/backup never follows them."""
    for folder_name in sorted(MANAGED_ROOTS):
        source = instance_dir / folder_name
        if _is_link_or_junction(source):
            raise FiercyPackError(
                f"Полный сброс остановлен: папка {folder_name} является ссылкой/junction. "
                "Убери ссылку вручную и повтори сброс."
            )
        if source.exists() and not source.is_dir():
            raise FiercyPackError(f"Полный сброс остановлен: {folder_name} не является папкой.")
        if not source.exists():
            continue
        for current, directories, filenames in os.walk(source, topdown=True, followlinks=False):
            current_path = Path(current)
            for name in list(directories) + list(filenames):
                child = current_path / name
                if _is_link_or_junction(child):
                    raise FiercyPackError(
                        f"Полный сброс остановлен: найден небезопасный путь {child}. "
                        "Ссылки и junction не удаляются автоматически."
                    )

    for filename in FULL_RESET_ROOT_FILES:
        source = instance_dir / filename
        if _is_link_or_junction(source):
            raise FiercyPackError(
                f"Полный сброс остановлен: {filename} является ссылкой/junction."
            )
        if source.exists() and not source.is_file():
            raise FiercyPackError(f"Полный сброс остановлен: {filename} не является файлом.")


def _safe_backup_directory(instance_dir: Path, backup_stamp: str) -> Path:
    stamp = str(backup_stamp).strip()
    if not stamp or stamp in {".", ".."} or Path(stamp).name != stamp or "/" in stamp or "\\" in stamp:
        raise FiercyPackError("Некорректное имя резервной копии полного сброса.")
    cursor = instance_dir
    parts = (".fiercy", "backups", "full-reset", stamp)
    for index, part in enumerate(parts):
        cursor = cursor / part
        if _is_link_or_junction(cursor):
            raise FiercyPackError(f"Небезопасный путь резервной копии: {cursor}")
        if cursor.exists() and not cursor.is_dir():
            raise FiercyPackError(f"Путь резервной копии не является папкой: {cursor}")
        # Never reuse a previous snapshot directory: each reset is immutable.
        cursor.mkdir(exist_ok=(index < len(parts) - 1))
    return cursor


def snapshot_full_reset(instance_dir: str | Path, backup_stamp: str) -> Path:
    """Copy all modpack roots/options before deleting anything. Never follow links."""
    root = Path(instance_dir).expanduser().resolve()
    _preflight_instance(root)
    backup_root = _safe_backup_directory(root, str(backup_stamp))

    # No destructive operation begins until every backup copy has completed.
    for folder_name in sorted(MANAGED_ROOTS):
        source = root / folder_name
        if source.exists():
            shutil.copytree(source, backup_root / folder_name, copy_function=shutil.copy2)
    for filename in FULL_RESET_ROOT_FILES:
        source = root / filename
        if source.is_file():
            shutil.copy2(source, backup_root / filename)
    return backup_root


def clear_full_reset_content(instance_dir: str | Path) -> None:
    """Clear only core pack directories and options; preserve player-content roots."""
    root = Path(instance_dir).expanduser().resolve()
    _preflight_instance(root)
    for folder_name in sorted(FULL_RESET_ROOTS):
        target = root / folder_name
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True, exist_ok=True)
    for filename in FULL_RESET_ROOT_FILES:
        target = root / filename
        if target.exists():
            target.unlink()


def restore_full_reset_backup(instance_dir: str | Path, backup_root: str | Path) -> None:
    """Restore the snapshot after a failed/cancelled reset."""
    root = Path(instance_dir).expanduser().resolve()
    backup = Path(backup_root).expanduser().resolve()
    _preflight_instance(root)
    expected_parent = (root / ".fiercy" / "backups" / "full-reset").resolve()
    if (backup == root or root not in backup.parents or backup.parent != expected_parent
            or not backup.is_dir()):
        raise FiercyPackError("Резервная копия находится вне каталога полного сброса или отсутствует.")

    for folder_name in sorted(MANAGED_ROOTS):
        target = root / folder_name
        if target.exists():
            shutil.rmtree(target)
        backup_folder = backup / folder_name
        if backup_folder.is_dir():
            shutil.copytree(backup_folder, target, copy_function=shutil.copy2)
        else:
            target.mkdir(parents=True, exist_ok=True)

    for filename in FULL_RESET_ROOT_FILES:
        target = root / filename
        if target.exists():
            target.unlink()
        backup_file = backup / filename
        if backup_file.is_file():
            shutil.copy2(backup_file, target)
