"""Configurable remote endpoints; GitHub remains the default provider.

Set FIERCY_REMOTE_CONFIG to an alternate JSON config or override individual
endpoints with FIERCY_* environment variables. A replacement provider must
serve the same release metadata contract until a dedicated adapter is added.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

_DEFAULTS = {
    "releases_api": "https://api.github.com/repos/MENDI213/FiercyLauncher/releases?per_page=20",
    "latest_release_api": "https://api.github.com/repos/MENDI213/FiercyLauncher/releases/latest",
    "launcher_content": "https://raw.githubusercontent.com/MENDI213/FiercyLauncher/main/content/launcher.json",
    "versions": "https://raw.githubusercontent.com/MENDI213/FiercyLauncher/main/content/versions.json",
    "fiercycity_catalog": "https://raw.githubusercontent.com/MENDI213/FiercyLauncher/main/content/fiercycity/catalog.json",
    "fiercyzombi_manifest": "https://raw.githubusercontent.com/MENDI213/FiercyZombi/main/fiercy-manifest.json",
    "fiercyzombi_files_base": "https://raw.githubusercontent.com/MENDI213/FiercyZombi/",
    "fiercyzombi_repository": "https://github.com/MENDI213/FiercyZombi",
    "fiercyzombi_manifest_history_api": "https://api.github.com/repos/MENDI213/FiercyZombi/commits",
    "allowed_hosts": ["api.github.com", "raw.githubusercontent.com", "github.com", "objects.githubusercontent.com"],
}


def load_remote_sources() -> dict:
    config = dict(_DEFAULTS)
    config_path = os.environ.get("FIERCY_REMOTE_CONFIG", "").strip()
    if not config_path:
        module_candidate = Path(__file__).resolve().parents[1] / "content" / "remote_sources.json"
        executable_candidate = Path(sys.executable).resolve().parent / "content" / "remote_sources.json"
        config_path = str(module_candidate if module_candidate.is_file() else executable_candidate)
    try:
        payload = json.loads(Path(config_path).read_text(encoding="utf-8"))
        if isinstance(payload, dict):
            for key in _DEFAULTS:
                value = payload.get(key)
                if key == "allowed_hosts" and isinstance(value, list):
                    config[key] = [str(host).lower().strip() for host in value if str(host).strip()]
                elif isinstance(value, str) and value.strip():
                    config[key] = value.strip()
    except (OSError, ValueError, TypeError):
        pass
    for key in _DEFAULTS:
        env_key = "FIERCY_" + key.upper()
        value = os.environ.get(env_key, "").strip()
        if value:
            config[key] = value.split(",") if key == "allowed_hosts" else value
    return config


REMOTE_SOURCES = load_remote_sources()


def remote_url(key: str, fallback: str = "") -> str:
    value = REMOTE_SOURCES.get(key, fallback)
    return str(value or fallback)


def allowed_remote_hosts() -> set[str]:
    return {str(host).lower().strip() for host in REMOTE_SOURCES.get("allowed_hosts", []) if str(host).strip()}
