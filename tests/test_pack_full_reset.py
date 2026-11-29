from pathlib import Path

import pytest

from pack_full_reset import (
    clear_full_reset_content,
    restore_full_reset_backup,
    snapshot_full_reset,
)


def write(root: Path, relative: str, data: bytes) -> Path:
    target = root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return target


def test_full_reset_snapshot_and_restore_cover_pack_roots_but_not_saves_or_logs(tmp_path):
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
        ".fiercy/managed-fiercyzombi.json": b"keep installation state until commit",
    }
    for relative, data in originals.items():
        write(instance, relative, data)

    backup = snapshot_full_reset(instance, "test-run")
    clear_full_reset_content(instance)

    for relative in list(originals):
        target = instance / relative
        if relative.startswith(("saves/", "screenshots/", "logs/", ".fiercy/")):
            assert target.read_bytes() == originals[relative]
        else:
            assert not target.exists()
    for folder in ("mods", "config", "defaultconfigs", "kubejs", "tacz",
                   "resourcepacks", "shaderpacks", "datapacks"):
        assert (instance / folder).is_dir()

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
