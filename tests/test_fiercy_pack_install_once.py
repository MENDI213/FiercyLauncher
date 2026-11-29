from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

pytest.importorskip("PyQt5")
from fiercy_pack import FiercyPackSyncWorker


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


def test_first_install_downloads_all_files_and_second_install_never_replaces_them(tmp_path):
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

    assert second["installation_already_complete"] is True
    assert calls == ["mods/example.jar", "config/mod-common.toml", "options.txt"]
    assert (worker.instance_dir / "mods/example.jar").read_bytes() == b"mod-v1"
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
    assert state["installation_mode"] == "one-time"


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
