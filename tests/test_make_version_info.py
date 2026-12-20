"""Regression tests for Windows code-page-safe version resource generation."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def test_version_resource_generator_is_safe_with_legacy_windows_code_page():
    root = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env["PYTHONUTF8"] = "0"
    env["PYTHONIOENCODING"] = "cp1252"

    result = subprocess.run(
        [sys.executable, "tools/make_version_info.py"],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        encoding="cp1252",
        errors="strict",
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "Generated build/version_info.txt" in result.stdout
    resource = (root / "build" / "version_info.txt").read_text(encoding="utf-8")
    assert "FileVersion" in resource
