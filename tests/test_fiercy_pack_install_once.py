from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

pytest.importorskip("PyQt5")
from core.fiercy_pack import FiercyPackSyncWorker


def _entry(path: str, data: bytes, revision: str = "a" * 40) -> dict:
    return {
        "path": path,
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "url": "https://raw.githubusercontent.com/MENDI213/FiercyZombi/" + revision + "/" + path,
        "delivery": "raw",
        "_test_data": data,
    }


def _manifest(entries: list[dict], revision: str = "a" * 40) -> dict:
    return {
        "pack": {"version": "1.0.0", "loader_version": "21.1.268",
                 "minecraft_version": "1.21.1", "loader": "neoforge"},
        "source": {"revision": revision},
        "files": entries,
    }


def _worker(tmp_path: Path, existing_install: bool = False) -> FiercyPackSyncWorker:
    return FiercyPackSyncWorker(
        tmp_path / "game", tmp_path / "instance", rate_limiter=None,
        ensure_runtime=False, existing_install=existing_install,
    )


def _fake_download(worker: FiercyPackSyncWorker, calls: list[str]) -> None:
    def download(entry, total_bytes, initial_done, progress_lock, progress_state):
        relative = entry["path"]
        destination = worker.instance_dir / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        content = entry["_test_data"]
        destination.write_bytes(content)
        with progress_lock:
            progress_state["downloaded"] += len(content)
        calls.append(relative)
        return relative, entry["sha256"], len(content)
    worker._download_one = download


def test_second_install_updates_official_mod_but_keeps_player_settings(tmp_path):
    worker = _worker(tmp_path)
    calls: list[str] = []
    _fake_download(worker, calls)
    entries = [
        _entry("mods/example.jar", b"mod-v1"),
        _entry("config/mod-common.toml", b"default-config"),
        _entry("options.txt", b"default-options"),
    ]

    first = worker._install_content_once(_manifest(entries), False, "")
    assert first["files_downloaded"] == 3
    assert set(calls) == {item["path"] for item in entries}

    # Simulate the player changing options and a config file after installation.
    (worker.instance_dir / "config/mod-common.toml").write_bytes(b"my-custom-config")
    (worker.instance_dir / "options.txt").write_bytes(b"my-custom-options")

    changed_entries = [
        _entry("mods/example.jar", b"mod-v2", revision="b" * 40),
        _entry("config/mod-common.toml", b"new-default-config", revision="b" * 40),
        _entry("options.txt", b"new-default-options", revision="b" * 40),
    ]
    second = worker._install_content_once(_manifest(changed_entries, "b" * 40), False, "")

    assert second["installation_already_complete"] is False
    assert second["files_updated"] == 1
    # Manifest entries are normalised/sorted by path before downloading;
    # only the official mod should be downloaded again. Player settings stay untouched.
    assert calls.count("mods/example.jar") == 2
    assert calls.count("config/mod-common.toml") == 1
    assert calls.count("options.txt") == 1
    assert len(calls) == 4
    assert (worker.instance_dir / "mods/example.jar").read_bytes() == b"mod-v2"
    assert (worker.instance_dir / "config/mod-common.toml").read_bytes() == b"my-custom-config"
    assert (worker.instance_dir / "options.txt").read_bytes() == b"my-custom-options"


def test_migration_of_an_existing_profile_preserves_present_files_and_only_installs_missing(tmp_path):
    worker = _worker(tmp_path, existing_install=True)
    instance = worker.instance_dir
    (instance / "config").mkdir(parents=True)
    (instance / "config/custom.toml").write_bytes(b"user-config")
    calls: list[str] = []
    _fake_download(worker, calls)
    entries = [
        _entry("config/custom.toml", b"pack-config"),
        _entry("mods/new-mod.jar", b"new-mod"),
    ]

    result = worker._install_content_once(_manifest(entries), False, "")
    assert calls == ["mods/new-mod.jar"]
    assert result["files_preserved"] == 1
    assert (instance / "config/custom.toml").read_bytes() == b"user-config"
    state = json.loads((instance / ".fiercy/managed-fiercyzombi.json").read_text("utf-8"))
    assert state["installation_complete"] is True
    assert state["installation_mode"] == "managed-updates"


def test_settings_reset_restores_only_config_defaultconfigs_kubejs_and_options(tmp_path):
    worker = _worker(tmp_path)
    instance = worker.instance_dir
    (instance / "mods").mkdir(parents=True)
    (instance / "mods/example.jar").write_bytes(b"user-mod")
    calls: list[str] = []
    _fake_download(worker, calls)
    entries = [
        _entry("mods/example.jar", b"pack-mod"),
        _entry("config/mod.toml", b"default-config"),
        _entry("defaultconfigs/world.json", b"default-world-config"),
        _entry("kubejs/server_scripts/main.js", b"default-script"),
        _entry("options.txt", b"default-options"),
    ]

    result = worker._reset_pack_settings(_manifest(entries))
    assert result["settings_reset"] is True
    assert set(calls) == {
        "config/mod.toml", "defaultconfigs/world.json",
        "kubejs/server_scripts/main.js", "options.txt",
    }
    assert (instance / "mods/example.jar").read_bytes() == b"user-mod"
    assert (instance / "options.txt").read_bytes() == b"default-options"


def test_legacy_profile_migrates_and_keeps_only_manifest_mods(tmp_path):
    worker = _worker(tmp_path, existing_install=True)
    instance = worker.instance_dir
    old_revision = "a" * 40
    new_revision = "b" * 40
    old_official = b"official-v1"
    removed_official = b"removed-official"
    player_edited = b"player-customised-official-mod"
    user_mod = b"my-private-mod"
    (instance / "mods").mkdir(parents=True)
    (instance / "mods/updated.jar").write_bytes(old_official)
    (instance / "mods/removed.jar").write_bytes(removed_official)
    (instance / "mods/edited.jar").write_bytes(player_edited)
    (instance / "mods/private.jar").write_bytes(user_mod)
    state_path = instance / ".fiercy" / "managed-fiercyzombi.json"
    state_path.parent.mkdir(parents=True)
    state_path.write_text(json.dumps({
        "schema_version": 1, "pack_id": "fiercyzombi",
        "manifest_revision": old_revision, "installation_complete": True, "files": {},
    }), encoding="utf-8")

    calls: list[str] = []
    _fake_download(worker, calls)
    old_manifest = _manifest([
        _entry("mods/updated.jar", old_official, old_revision),
        _entry("mods/removed.jar", removed_official, old_revision),
        _entry("mods/edited.jar", b"original-before-player-edit", old_revision),
    ], old_revision)
    new_manifest = _manifest([
        _entry("mods/updated.jar", b"official-v2", new_revision),
        _entry("mods/new.jar", b"new-official", new_revision),
    ], new_revision)

    result = worker._install_content_once(
        new_manifest, False, "", previous_manifest=old_manifest
    )

    assert set(calls) == {"mods/updated.jar", "mods/new.jar"}
    assert result["files_updated"] == 1
    assert result["files_removed"] == 3
    assert (instance / "mods/updated.jar").read_bytes() == b"official-v2"
    assert not (instance / "mods/removed.jar").exists()
    assert not (instance / "mods/edited.jar").exists()
    assert not (instance / "mods/private.jar").exists()


def test_full_reset_reinstalls_pack_files_without_clearing_player_data_roots(tmp_path):
    worker = _worker(tmp_path, existing_install=True)
    instance = worker.instance_dir
    (instance / "mods").mkdir(parents=True)
    (instance / "mods/private.jar").write_bytes(b"my private mod")
    (instance / "config").mkdir(parents=True)
    (instance / "config/custom.toml").write_bytes(b"my config")
    (instance / "options.txt").write_bytes(b"my options")

    player_data = {
        "datapacks/custom-map.zip": b"my datapack",
        "tacz/custom-tacpack.zip": b"my tac pack",
        "resourcepacks/personal.zip": b"my resource pack",
        "resourcepacks/official.zip": b"old official resource pack",
        "shaderpacks/personal.zip": b"my shader",
        "shaderpacks/official.zip": b"old official shader",
        "xaero/world-map/test-map.dat": b"my explored map",
        "XaeroWaypoints_BACKUP240807/waypoints.txt": b"my waypoint backup",
        "map exports/my-map.zip": b"my exported map",
        "saves/world/level.dat": b"keep my world",
        "screenshots/keep.png": b"keep screenshot",
    }
    for relative, content in player_data.items():
        target = instance / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)

    calls: list[str] = []
    _fake_download(worker, calls)
    entries = [
        _entry("mods/official.jar", b"official mod"),
        _entry("config/default.toml", b"official config"),
        _entry("options.txt", b"default options"),
        _entry("resourcepacks/official.zip", b"new official resource pack"),
        _entry("shaderpacks/official.zip", b"new official shader"),
        _entry("tacz/official-tacpack.zip", b"official tac pack"),
        _entry("datapacks/official-map.zip", b"official datapack"),
    ]

    result = worker._full_reset_pack(_manifest(entries))

    assert result["full_reset"] is True
    assert result["files_downloaded"] == len(entries)
    assert set(calls) == {item["path"] for item in entries}
    assert (instance / "mods/official.jar").read_bytes() == b"official mod"
    assert not (instance / "mods/private.jar").exists()
    assert not (instance / "config/custom.toml").exists()
    assert (instance / "config/default.toml").read_bytes() == b"official config"
    assert (instance / "options.txt").read_bytes() == b"default options"

    for relative, expected in player_data.items():
        target = instance / relative
        if relative == "resourcepacks/official.zip":
            assert target.read_bytes() == b"new official resource pack"
        elif relative == "shaderpacks/official.zip":
            assert target.read_bytes() == b"new official shader"
        else:
            assert target.read_bytes() == expected

    backup = Path(result["backup_directory"])
    assert (backup / "mods/private.jar").read_bytes() == b"my private mod"
    assert (backup / "config/custom.toml").read_bytes() == b"my config"
    assert (backup / "options.txt").read_bytes() == b"my options"
    assert (backup / "resourcepacks/personal.zip").read_bytes() == b"my resource pack"
    assert (backup / "datapacks/custom-map.zip").read_bytes() == b"my datapack"


def test_full_reset_failure_rolls_back_original_pack_files(tmp_path):
    from core.fiercy_pack_manifest import FiercyPackError

    worker = _worker(tmp_path, existing_install=True)
    instance = worker.instance_dir
    (instance / "mods").mkdir(parents=True)
    (instance / "mods/private.jar").write_bytes(b"my private mod")
    (instance / "config").mkdir(parents=True)
    (instance / "config/custom.toml").write_bytes(b"my config")
    (instance / "saves/world").mkdir(parents=True)
    (instance / "saves/world/level.dat").write_bytes(b"keep my world")
    attempts = []

    def fail_second_download(entry, total_bytes, initial_done, progress_lock, progress_state):
        attempts.append(entry["path"])
        if len(attempts) == 1:
            destination = instance / entry["path"]
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(entry["_test_data"])
            return entry["path"], entry["sha256"], len(entry["_test_data"])
        raise OSError("simulated network error")

    worker._download_one = fail_second_download
    entries = [
        _entry("mods/official.jar", b"official mod"),
        _entry("config/default.toml", b"official config"),
    ]

    with pytest.raises(FiercyPackError, match="автоматически восстановлены"):
        worker._full_reset_pack(_manifest(entries))

    assert (instance / "mods/private.jar").read_bytes() == b"my private mod"
    assert (instance / "config/custom.toml").read_bytes() == b"my config"
    assert not (instance / "mods/official.jar").exists()
    assert (instance / "saves/world/level.dat").read_bytes() == b"keep my world"


def test_orphaned_official_mod_is_removed_after_ownership_recovery(tmp_path):
    """A previous launcher may have advanced the revision but lost the file SHA."""
    worker = _worker(tmp_path, existing_install=True)
    instance = worker.instance_dir
    orphan = b"official female zombie mod"
    orphan_path = instance / "mods/female_zombie_mod-1.21.1-1.6.jar"
    orphan_path.parent.mkdir(parents=True)
    orphan_path.write_bytes(orphan)

    old_revision = "a" * 40
    current_revision = "b" * 40
    state_path = instance / ".fiercy" / "managed-fiercyzombi.json"
    state_path.parent.mkdir(parents=True)
    state_path.write_text(json.dumps({
        "schema_version": 3,
        "pack_id": "fiercyzombi",
        "manifest_revision": old_revision,
        "installation_complete": True,
        "files": {},
    }), encoding="utf-8")

    worker._recover_historical_removed_files = lambda manifest: {
        "mods/female_zombie_mod-1.21.1-1.6.jar": {
            "sha256": hashlib.sha256(orphan).hexdigest(),
            "size": len(orphan),
            "revision": old_revision,
        }
    }

    result = worker._install_content_once(_manifest([], current_revision), False, "")

    assert result["files_removed"] == 1
    assert not orphan_path.exists()
    backup_root = Path(result["backup_directory"])
    assert (backup_root / "mods/female_zombie_mod-1.21.1-1.6.jar").read_bytes() == orphan
    new_state = json.loads(state_path.read_text(encoding="utf-8"))
    assert new_state["manifest_revision"] == current_revision
    assert "mods/female_zombie_mod-1.21.1-1.6.jar" not in new_state["files"]


def test_unknown_local_mod_is_removed_without_historical_ownership_lookup(tmp_path):
    worker = _worker(tmp_path, existing_install=True)
    instance = worker.instance_dir
    orphan_path = instance / "mods/unknown.jar"
    orphan_path.parent.mkdir(parents=True)
    orphan_path.write_bytes(b"unknown local mod")

    old_revision = "a" * 40
    current_revision = "b" * 40
    state_path = instance / ".fiercy" / "managed-fiercyzombi.json"
    state_path.parent.mkdir(parents=True)
    state_path.write_text(json.dumps({
        "schema_version": 3,
        "pack_id": "fiercyzombi",
        "manifest_revision": old_revision,
        "installation_complete": True,
        "files": {},
    }), encoding="utf-8")

    result = worker._install_content_once(_manifest([], current_revision), False, "")

    saved_state = json.loads(state_path.read_text(encoding="utf-8"))
    assert result["files_removed"] == 1
    assert saved_state["manifest_revision"] == current_revision
    assert not orphan_path.exists()
