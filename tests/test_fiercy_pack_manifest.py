from __future__ import annotations

import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from core.fiercy_pack_manifest import (
    FiercyPackError,
    _safe_destination,
    is_settings_pack_path,
    normalise_pack_path,
    validate_pack_manifest,
)


REVISION = "a" * 40


def _manifest(files=None, **pack_overrides):
    pack = {
        "id": "fiercyzombi",
        "name": "FiercyZombi",
        "version": "1.0.0",
        "description": "Test pack",
        "minecraft_version": "1.21.1",
        "loader": "neoforge",
        "loader_version": "21.1.268",
        "java_major": 21,
        "recommended_ram_gb": 8,
    }
    pack.update(pack_overrides)
    return {
        "schema_version": 1,
        "pack": pack,
        "source": {"revision": REVISION},
        "files": files if files is not None else [],
    }


def test_empty_manifest_is_rejected_to_prevent_accidental_pack_wipe():
    with pytest.raises(FiercyPackError, match="пуст"):
        validate_pack_manifest(_manifest([]))


def test_manifest_pins_file_url_to_known_repo_and_commit():
    digest = hashlib.sha256(b"test").hexdigest()
    result = validate_pack_manifest(_manifest([
        {"path": "mods/example mod.jar", "size": 4, "sha256": digest,
         "url": "https://evil.example/steal.jar"}
    ]))
    entry = result["files"][0]
    assert entry["url"] == (
        "https://raw.githubusercontent.com/MENDI213/FiercyZombi/"
        f"{REVISION}/mods/example%20mod.jar"
    )
    assert "evil.example" not in entry["url"]


@pytest.mark.parametrize("path", [
    "../evil.jar", "mods/../../saves/world.zip", "/mods/mod.jar",
    r"mods\mod.jar", "saves/world.zip", "optionsof.txt", "mods/.gitkeep", "mods/test.pw.toml",
])
def test_unsafe_or_non_runtime_paths_are_rejected(path):
    with pytest.raises(FiercyPackError):
        normalise_pack_path(path)


def test_all_pack_content_roots_are_supported_recursively():
    allowed = [
        "mods/a.jar", "config/nested/options.txt", "defaultconfigs/a.json",
        "kubejs/server_scripts/main.js", "tacz/custom/a.zip",
        "resourcepacks/a.zip", "shaderpacks/a.zip", "datapacks/world/data.zip",
    ]
    assert [normalise_pack_path(path) for path in allowed] == allowed


def test_root_minecraft_options_file_is_allowed_but_other_root_files_are_not():
    assert normalise_pack_path("options.txt") == "options.txt"
    with pytest.raises(FiercyPackError):
        normalise_pack_path("servers.dat")


def test_settings_reset_scope_includes_only_configs_scripts_and_minecraft_options():
    assert is_settings_pack_path("config/some-mod/client.toml")
    assert is_settings_pack_path("defaultconfigs/world.json")
    assert is_settings_pack_path("kubejs/server_scripts/main.js")
    assert is_settings_pack_path("options.txt")
    assert not is_settings_pack_path("mods/example.jar")
    assert not is_settings_pack_path("tacz/custom-pack.zip")
    assert not is_settings_pack_path("shaderpacks/default.zip")


def test_large_file_uses_commit_specific_release_asset():
    digest = hashlib.sha256(b"large-content").hexdigest()
    payload = _manifest([
        {"path": "tacz/custom/gunpack.zip", "size": 150 * 1024 * 1024,
         "sha256": digest, "delivery": "release_asset", "asset_name": f"{digest}.bin"}
    ])
    payload["source"]["release_tag"] = "fiercyzombi-assets"
    entry = validate_pack_manifest(payload)["files"][0]
    assert entry["url"] == (
        "https://github.com/MENDI213/FiercyZombi/releases/download/"
        f"fiercyzombi-assets/{digest}.bin"
    )
    assert entry["delivery"] == "release_asset"


def test_large_file_cannot_choose_arbitrary_release_asset():
    digest = hashlib.sha256(b"large-content").hexdigest()
    payload = _manifest([
        {"path": "tacz/custom/gunpack.zip", "size": 150 * 1024 * 1024,
         "sha256": digest, "delivery": "release_asset", "asset_name": "evil.bin"}
    ])
    payload["source"]["release_tag"] = "fiercyzombi-assets"
    with pytest.raises(FiercyPackError, match="недоверенный Release asset"):
        validate_pack_manifest(payload)


def test_manifest_rejects_duplicate_case_insensitive_paths():
    digest = hashlib.sha256(b"x").hexdigest()
    with pytest.raises(FiercyPackError, match="повторяется"):
        validate_pack_manifest(_manifest([
            {"path": "mods/Example.jar", "size": 1, "sha256": digest},
            {"path": "mods/example.jar", "size": 1, "sha256": digest},
        ]))


def test_manifest_rejects_invalid_hash_or_revision():
    with pytest.raises(FiercyPackError, match="SHA-256"):
        validate_pack_manifest(_manifest([
            {"path": "mods/a.jar", "size": 1, "sha256": "bad"},
        ]))
    digest = hashlib.sha256(b"x").hexdigest()
    bad = _manifest([{"path": "mods/a.jar", "size": 1, "sha256": digest}])
    bad["source"]["revision"] = "main"
    with pytest.raises(FiercyPackError, match="commit SHA"):
        validate_pack_manifest(bad)


def test_manifest_requires_supported_minecraft_and_neoforge_version():
    digest = hashlib.sha256(b"x").hexdigest()
    files = [{"path": "mods/a.jar", "size": 1, "sha256": digest}]
    with pytest.raises(FiercyPackError, match="Minecraft 1.21.1"):
        validate_pack_manifest(_manifest(files, minecraft_version="1.20.1"))
    with pytest.raises(FiercyPackError, match="21.1.x"):
        validate_pack_manifest(_manifest(files, loader_version="21.2.1"))


def test_safe_destination_stays_inside_instance(tmp_path):
    target = _safe_destination(tmp_path, "tacz/custom/pack.zip")
    assert target == tmp_path.resolve() / "tacz" / "custom" / "pack.zip"
    with pytest.raises(FiercyPackError):
        _safe_destination(tmp_path, "../../outside.txt")


def test_safe_destination_rejects_symlink_escape(tmp_path):
    outside = tmp_path.parent / f"{tmp_path.name}-outside"
    outside.mkdir()
    link = tmp_path / "mods"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("Symlinks are unavailable in this environment")
    with pytest.raises(FiercyPackError, match="ссылку"):
        _safe_destination(tmp_path, "mods/evil.jar")
