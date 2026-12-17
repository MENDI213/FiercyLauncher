from __future__ import annotations

import hashlib

import pytest
from pathlib import Path

from core.pack_update_policy import build_pack_update_plan, build_settings_reset_state


def digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def entry(path: str, data: bytes) -> dict:
    return {"path": path, "sha256": digest(data), "size": len(data), "url": "https://example.invalid/file"}


def write(root: Path, relative: str, data: bytes) -> Path:
    target = root.joinpath(*relative.split("/"))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return target


def test_official_changed_file_is_updated_only_when_local_hash_is_unchanged(tmp_path: Path):
    old = b"official-v1"
    new = b"official-v2"
    write(tmp_path, "mods/official.jar", old)
    plan = build_pack_update_plan(
        [entry("mods/official.jar", new)],
        {"mods/official.jar": {"sha256": digest(old), "size": len(old)}},
        tmp_path,
    )
    assert [item["path"] for item in plan["updates"]] == ["mods/official.jar"]
    assert plan["downloads"] == []
    assert plan["next_files"]["mods/official.jar"]["sha256"] == digest(new)


def test_player_edited_official_mod_is_replaced_to_match_github(tmp_path: Path):
    baseline = b"official-v1"
    player_edit = b"my edited mod"
    upstream = b"official-v2"
    write(tmp_path, "mods/official.jar", player_edit)
    plan = build_pack_update_plan(
        [entry("mods/official.jar", upstream)],
        {"mods/official.jar": {"sha256": digest(baseline), "size": len(baseline)}},
        tmp_path,
    )
    assert [item["path"] for item in plan["updates"]] == ["mods/official.jar"]
    assert plan["downloads"] == []
    assert "mods/official.jar" not in plan["preserved"]
    assert plan["next_files"]["mods/official.jar"]["sha256"] == digest(upstream)


def test_user_added_mod_is_removed_but_resourcepack_is_preserved(tmp_path: Path):
    local_mod = b"my private mod"
    local_pack = b"my private resource pack"
    write(tmp_path, "mods/my-mod.jar", local_mod)
    write(tmp_path, "resourcepacks/personal.zip", local_pack)
    plan = build_pack_update_plan(
        [entry("mods/my-mod.jar", b"upstream collision"), entry("resourcepacks/personal.zip", b"upstream collision")],
        {},
        tmp_path,
    )
    assert plan["downloads"] == []
    assert [item["path"] for item in plan["updates"]] == ["mods/my-mod.jar"]
    assert plan["removals"] == []
    assert plan["preserved"] == ["resourcepacks/personal.zip"]
    assert plan["next_files"]["mods/my-mod.jar"]["sha256"] == digest(b"upstream collision")


def test_settings_are_never_overwritten_during_normal_pack_update(tmp_path: Path):
    player_config = b"my custom config"
    player_options = b"my graphics settings"
    write(tmp_path, "config/example.toml", player_config)
    write(tmp_path, "options.txt", player_options)
    plan = build_pack_update_plan(
        [entry("config/example.toml", b"new official config"), entry("options.txt", b"default options")],
        {
            "config/example.toml": {"sha256": digest(b"old official config"), "size": 1},
            "options.txt": {"sha256": digest(b"old options"), "size": 1},
        },
        tmp_path,
    )
    assert plan["downloads"] == []
    assert plan["updates"] == []
    assert set(plan["preserved"]) == {"config/example.toml", "options.txt"}
    assert plan["next_files"]["config/example.toml"]["sha256"] == digest(b"old official config")
    assert plan["next_files"]["options.txt"]["sha256"] == digest(b"old options")


def test_new_official_file_is_downloaded_when_missing(tmp_path: Path):
    plan = build_pack_update_plan(
        [entry("mods/new-official.jar", b"new jar")], {}, tmp_path,
    )
    assert [item["path"] for item in plan["downloads"]] == ["mods/new-official.jar"]


def test_removed_official_unchanged_file_is_scheduled_for_backup_and_removal(tmp_path: Path):
    original = b"official old jar"
    write(tmp_path, "mods/removed.jar", original)
    plan = build_pack_update_plan(
        [], {"mods/removed.jar": {"sha256": digest(original), "size": len(original)}}, tmp_path,
    )
    assert plan["removals"] == ["mods/removed.jar"]
    assert plan["next_files"] == {}


def test_removed_player_edited_mod_is_removed_to_match_github(tmp_path: Path):
    original = b"official old jar"
    write(tmp_path, "mods/removed.jar", b"player edit")
    plan = build_pack_update_plan(
        [], {"mods/removed.jar": {"sha256": digest(original), "size": len(original)}}, tmp_path,
    )
    assert plan["removals"] == ["mods/removed.jar"]
    assert plan["preserved"] == []
    assert plan["next_files"] == {}


def test_obsolete_settings_are_preserved_until_explicit_reset(tmp_path: Path):
    config = b"player config"
    write(tmp_path, "config/old-mod.toml", config)
    plan = build_pack_update_plan(
        [], {"config/old-mod.toml": {"sha256": digest(b"official config"), "size": 1}}, tmp_path,
    )
    assert plan["removals"] == []
    assert plan["preserved"] == ["config/old-mod.toml"]
    assert "config/old-mod.toml" in plan["next_files"]


def test_invalid_registry_path_is_never_read_or_removed(tmp_path: Path):
    outside = tmp_path.parent / "outside.txt"
    outside.write_bytes(b"keep")
    plan = build_pack_update_plan(
        [], {"../../outside.txt": {"sha256": digest(b"keep"), "size": 4}}, tmp_path,
    )
    assert plan["removals"] == []
    assert outside.read_bytes() == b"keep"


def test_new_texturepacks_are_not_added_during_update(tmp_path: Path):
    previous = {
        "mods/official.jar": {"sha256": digest(b"old mod"), "size": 7},
        "resourcepacks/old.zip": {"sha256": digest(b"old texture"), "size": 11},
    }
    write(tmp_path, "mods/official.jar", b"old mod")
    write(tmp_path, "resourcepacks/old.zip", b"old texture")
    plan = build_pack_update_plan(
        [entry("mods/official.jar", b"old mod"), entry("resourcepacks/new.zip", b"new texture")],
        previous,
        tmp_path,
    )
    assert plan["downloads"] == []
    assert plan["updates"] == []
    assert plan["removals"] == []
    assert "resourcepacks/old.zip" in plan["next_files"]
    assert "resourcepacks/new.zip" not in plan["next_files"]


def test_texturepacks_and_shaders_are_not_updated_or_removed(tmp_path: Path):
    old_texture = b"official texture v1"
    old_shader = b"official shader v1"
    write(tmp_path, "resourcepacks/official.zip", old_texture)
    write(tmp_path, "shaderpacks/official.zip", old_shader)
    plan = build_pack_update_plan(
        [],
        {
            "resourcepacks/official.zip": {"sha256": digest(old_texture), "size": len(old_texture)},
            "shaderpacks/official.zip": {"sha256": digest(old_shader), "size": len(old_shader)},
        },
        tmp_path,
    )
    assert plan["removals"] == []
    assert set(plan["preserved"]) == {"resourcepacks/official.zip", "shaderpacks/official.zip"}
    assert set(plan["next_files"]) == {"resourcepacks/official.zip", "shaderpacks/official.zip"}


def test_missing_previously_managed_settings_remain_missing_until_reset(tmp_path: Path):
    plan = build_pack_update_plan(
        [entry("config/mod.toml", b"default config")],
        {"config/mod.toml": {"sha256": digest(b"old config"), "size": 10}},
        tmp_path,
    )
    assert plan["downloads"] == []
    assert plan["updates"] == []
    assert "config/mod.toml" in plan["preserved"]
    assert "config/mod.toml" in plan["next_files"]


def test_new_settings_file_in_release_waits_for_explicit_reset(tmp_path: Path):
    plan = build_pack_update_plan(
        [entry("config/new-mod.toml", b"default config")],
        {"mods/existing.jar": {"sha256": digest(b"official"), "size": 8}},
        tmp_path,
    )
    assert plan["downloads"] == []
    assert plan["updates"] == []
    assert "config/new-mod.toml" in plan["preserved"]
    assert "config/new-mod.toml" not in plan["next_files"]


def test_settings_reset_does_not_mark_modpack_content_revision_as_updated():
    state = {
        "manifest_revision": "old-content-revision",
        "pack_version": "1.0.0",
        "installation_complete": True,
        "files": {"mods/old.jar": {"sha256": digest(b"old")}},
    }
    next_files = dict(state["files"])
    next_files["config/mod.toml"] = {"sha256": digest(b"defaults")}

    updated = build_settings_reset_state(
        state, next_files, "new-release-revision", "2026-11-29T12:00:00Z",
    )

    assert updated["manifest_revision"] == "old-content-revision"
    assert updated["pack_version"] == "1.0.0"
    assert updated["settings_manifest_revision"] == "new-release-revision"
    assert updated["files"]["mods/old.jar"] == state["files"]["mods/old.jar"]
    assert "config/mod.toml" in updated["files"]


def test_disabled_official_mod_is_removed_and_active_github_mod_is_downloaded(tmp_path: Path):
    old = b"official-v1"
    new = b"official-v2"
    write(tmp_path, "mods/official.jar.disabled", old)
    plan = build_pack_update_plan(
        [entry("mods/official.jar", new)],
        {"mods/official.jar": {"sha256": digest(old), "size": len(old)}},
        tmp_path,
    )
    assert [item["path"] for item in plan["downloads"]] == ["mods/official.jar"]
    assert plan["updates"] == []
    assert plan["removals"] == ["mods/official.jar.disabled"]
    assert plan["next_files"]["mods/official.jar"]["sha256"] == digest(new)


def test_player_edited_disabled_mod_is_replaced_by_active_github_mod(tmp_path: Path):
    baseline = b"official-v1"
    player_edit = b"my customised disabled mod"
    write(tmp_path, "mods/official.jar.disabled", player_edit)
    plan = build_pack_update_plan(
        [entry("mods/official.jar", b"official-v2")],
        {"mods/official.jar": {"sha256": digest(baseline), "size": len(baseline)}},
        tmp_path,
    )
    assert plan["updates"] == []
    assert [item["path"] for item in plan["downloads"]] == ["mods/official.jar"]
    assert plan["removals"] == ["mods/official.jar.disabled"]
    assert plan["preserved"] == []


def test_untracked_disabled_mod_is_removed_when_github_has_active_mod(tmp_path: Path):
    personal = b"my own disabled mod"
    write(tmp_path, "mods/personal.jar.disabled", personal)
    plan = build_pack_update_plan(
        [entry("mods/personal.jar", b"official with same filename")], {}, tmp_path,
    )
    assert [item["path"] for item in plan["downloads"]] == ["mods/personal.jar"]
    assert plan["updates"] == []
    assert plan["removals"] == ["mods/personal.jar.disabled"]
    assert plan["preserved"] == []


def test_removed_disabled_mod_is_removed_when_github_no_longer_has_it(tmp_path: Path):
    original = b"official disabled mod"
    write(tmp_path, "mods/removed.jar.disabled", original)
    plan = build_pack_update_plan(
        [], {"mods/removed.jar": {"sha256": digest(original), "size": len(original)}}, tmp_path,
    )
    assert plan["removals"] == ["mods/removed.jar.disabled"]
    assert plan["preserved"] == []


def test_launch_requires_a_fresh_manifest_and_rejects_cached_fallback():
    from core.fiercy_pack_manifest import FiercyPackError
    from core.pack_update_policy import require_fresh_manifest_for_launch

    require_fresh_manifest_for_launch(False, "")
    with pytest.raises(FiercyPackError, match="Запуск FiercyZombi заблокирован"):
        require_fresh_manifest_for_launch(True, "GitHub временно недоступен")


def test_fresh_manifest_launch_gate_explains_why_offline_cache_is_not_enough():
    from core.fiercy_pack_manifest import FiercyPackError
    from core.pack_update_policy import require_fresh_manifest_for_launch

    with pytest.raises(FiercyPackError, match="GitHub временно недоступен"):
        require_fresh_manifest_for_launch(True, "GitHub временно недоступен")


def test_legacy_migration_adopts_only_files_matching_previous_manifest(tmp_path: Path):
    from core.pack_update_policy import build_legacy_ownership_registry

    old_mod = b"official-old"
    edited_mod = b"player-edited-official"
    user_mod = b"my-private-mod"
    write(tmp_path, "mods/official.jar", old_mod)
    write(tmp_path, "mods/edited.jar", edited_mod)
    write(tmp_path, "mods/private.jar", user_mod)
    old_manifest = {
        "source": {"revision": "a" * 40},
        "files": [
            entry("mods/official.jar", old_mod),
            entry("mods/edited.jar", b"official-before-edit"),
            # A private mod is deliberately absent from the previous manifest.
        ],
    }

    registry = build_legacy_ownership_registry(old_manifest, tmp_path)

    assert set(registry) == {"mods/official.jar"}
    assert registry["mods/official.jar"]["sha256"] == digest(old_mod)
    assert registry["mods/official.jar"]["revision"] == "a" * 40


def test_legacy_migration_enables_official_update_removal_and_new_download(tmp_path: Path):
    from core.pack_update_policy import build_legacy_ownership_registry

    old_mod = b"old-official-version"
    changed_mod = b"new-official-version"
    removed_mod = b"removed-official"
    write(tmp_path, "mods/updated.jar", old_mod)
    write(tmp_path, "mods/removed.jar", removed_mod)
    old_manifest = {
        "source": {"revision": "a" * 40},
        "files": [entry("mods/updated.jar", old_mod), entry("mods/removed.jar", removed_mod)],
    }
    previous = build_legacy_ownership_registry(old_manifest, tmp_path)

    plan = build_pack_update_plan(
        [entry("mods/updated.jar", changed_mod), entry("mods/new.jar", b"new-mod")],
        previous, tmp_path,
    )

    assert [item["path"] for item in plan["updates"]] == ["mods/updated.jar"]
    assert [item["path"] for item in plan["downloads"]] == ["mods/new.jar"]
    assert plan["removals"] == ["mods/removed.jar"]


def test_legacy_migration_recognises_disabled_official_mod_without_reenabling_it(tmp_path: Path):
    from core.pack_update_policy import build_legacy_ownership_registry

    old_mod = b"official-disabled-mod"
    write(tmp_path, "mods/disabled.jar.disabled", old_mod)
    registry = build_legacy_ownership_registry(
        {"source": {"revision": "b" * 40}, "files": [entry("mods/disabled.jar", old_mod)]},
        tmp_path,
    )
    assert set(registry) == {"mods/disabled.jar"}



def test_datapacks_with_custom_map_content_are_preserved_on_regular_updates(tmp_path: Path):
    custom_map = b"player map datapack"
    write(tmp_path, "datapacks/my-custom-map.zip", custom_map)
    plan = build_pack_update_plan(
        [entry("datapacks/my-custom-map.zip", b"new repository file")],
        {"datapacks/my-custom-map.zip": {"sha256": digest(b"old repository file"), "size": 1}},
        tmp_path,
    )
    assert plan["downloads"] == []
    assert plan["updates"] == []
    assert plan["removals"] == []
    assert "datapacks/my-custom-map.zip" in plan["preserved"]
    assert plan["next_files"]["datapacks/my-custom-map.zip"]["sha256"] == digest(b"old repository file")
    assert (tmp_path / "datapacks/my-custom-map.zip").read_bytes() == custom_map


def test_removed_tracked_datapack_is_preserved_on_regular_updates(tmp_path: Path):
    custom_map = b"custom map datapack"
    write(tmp_path, "datapacks/custom-map.zip", custom_map)
    plan = build_pack_update_plan(
        [],
        {"datapacks/custom-map.zip": {"sha256": digest(custom_map), "size": len(custom_map)}},
        tmp_path,
    )
    assert plan["removals"] == []
    assert plan["preserved"] == ["datapacks/custom-map.zip"]
    assert "datapacks/custom-map.zip" in plan["next_files"]
    assert (tmp_path / "datapacks/custom-map.zip").read_bytes() == custom_map


def test_first_install_still_downloads_missing_manifest_datapacks(tmp_path: Path):
    plan = build_pack_update_plan(
        [entry("datapacks/official-map-content.zip", b"official map content")],
        {},
        tmp_path,
    )
    assert [item["path"] for item in plan["downloads"]] == ["datapacks/official-map-content.zip"]
