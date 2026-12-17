from __future__ import annotations

import json
from pathlib import Path

from packaging.version import Version

from config.version import LAUNCHER_VERSION

ROOT = Path(__file__).resolve().parents[1]


def test_public_release_config_matches_client_version():
    config = json.loads((ROOT / "content" / "launcher.json").read_text(encoding="utf-8"))
    launcher = config["launcher"]
    assert Version(launcher["latest_version"]) == Version(LAUNCHER_VERSION)
    assert Version(launcher["minimum_version"]) <= Version(LAUNCHER_VERSION)


def test_fiercycity_catalog_uses_versioned_build_metadata():
    catalog = json.loads((ROOT / "content" / "fiercycity" / "catalog.json").read_text(encoding="utf-8"))
    assert catalog["schema"] >= 2
    assert catalog["builds"]
    assert all(item.get("id") and item.get("capabilities") for item in catalog["builds"])
