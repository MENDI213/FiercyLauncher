from pathlib import Path

import pytest

from core.pack_full_reset import (
    clear_full_reset_content,
    restore_full_reset_backup,
    snapshot_full_reset,
)


def write(root: Path, relative: str, data: bytes) -> Path:
    target = root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return target


def test_full_reset_preserves_player_content_roots_and_restores_backup(tmp_path):
    instance = tmp_path / "instance"
    originals = {
        "mods/private.jar": b"private mod",
        "config/custom.toml": b"custom config",
        "defaultconfigs/world.json": b"world defaults",
        "kubejs/server_scripts/custom.js": b"custom script",
        "tacz/custom.zip": b"custom tacz",
        "resourcepacks/custom.zip": b"custom resources",
        "shaderpacks/custom.zip": b"custom shaders",
        "datapacks/custom.zip": b"custom datapack",
        "options.txt": b"graphics options",
        "optionsof.txt": b"optifine options",
        "optionsshaders.txt": b"shader options",
        "optionsprofiles.txt": b"profile options",
        "saves/world/level.dat": b"keep world",
        "screenshots/keep.png": b"keep screenshot",
        "logs/latest.log": b"keep log",
        "xaero/world-map/test-map.dat": b"keep map tiles",
        "XaeroWaypoints_BACKUP240807/waypoints.txt": b"keep waypoints",
        "map exports/exported-map.zip": b"keep map export",
        ".fiercy/managed-fiercyzombi.json": b"keep installation state until commit",
    }
    for relative, data in originals.items():
        write(instance, relative, data)

    backup = snapshot_full_reset(instance, "test-run")
    clear_full_reset_content(instance)

    reset_roots = ("mods/", "config/", "defaultconfigs/", "kubejs/")
    reset_files = {"options.txt", "optionsof.txt", "optionsshaders.txt", "optionsprofiles.txt"}
    for relative, expected in originals.items():
        target = instance / relative
        if relative.startswith(reset_roots) or relative in reset_files:
            assert not target.exists()
        else:
            assert target.read_bytes() == expected

    for folder in ("mods", "config", "defaultconfigs", "kubejs", "tacz",
                   "resourcepacks", "shaderpacks", "datapacks"):
        assert (instance / folder).is_dir()

    # Snapshot all managed roots so rollback can restore files overwritten by
    # manifest downloads in player-content roots without deleting them on success.
    for relative, expected in originals.items():
        if relative.startswith(("tacz/", "resourcepacks/", "shaderpacks/", "datapacks/")):
            assert (backup / relative).read_bytes() == expected

    # Simulate partial download, then verify rollback brings every file back.
    write(instance, "mods/new-official.jar", b"partial new install")
    restore_full_reset_backup(instance, backup)
    for relative, expected in originals.items():
        assert (instance / relative).read_bytes() == expected
    assert not (instance / "mods/new-official.jar").exists()


def test_full_reset_refuses_to_follow_a_symlink_before_deleting_content(tmp_path):
    instance = tmp_path / "instance"
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "important.txt").write_bytes(b"not for reset")
    (instance / "mods").mkdir(parents=True)
    (instance / "mods/personal.jar").write_bytes(b"keep")
    try:
        (instance / "config").symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("Symlinks are unavailable on this platform")

    with pytest.raises(Exception, match="ссылк|symlink|junction"):
        snapshot_full_reset(instance, "unsafe-run")
    assert (instance / "mods/personal.jar").read_bytes() == b"keep"
    assert (outside / "important.txt").read_bytes() == b"not for reset"
