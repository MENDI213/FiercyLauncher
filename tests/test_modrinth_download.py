from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest
import requests

import core.mod_service as mod_service
def test_modrinth_timeout_closes_temp_handle_before_cleanup(tmp_path, monkeypatch):
    destination = tmp_path / "mods" / "example.jar"
    created_fds: list[int] = []
    real_mkstemp = tempfile.mkstemp
    real_safe_unlink = mod_service.safe_unlink
    cleanup_calls = {"count": 0}

    def tracked_mkstemp(*args, **kwargs):
        fd, name = real_mkstemp(*args, **kwargs)
        created_fds.append(fd)
        return fd, name

    def timeout(*args, **kwargs):
        raise requests.exceptions.ConnectTimeout("simulated CDN timeout")

    def assert_closed_then_unlink(path, **kwargs):
        cleanup_calls["count"] += 1
        for fd in created_fds:
            with pytest.raises(OSError):
                os.fstat(fd)
        return real_safe_unlink(path, **kwargs)

    monkeypatch.setattr(mod_service.tempfile, "mkstemp", tracked_mkstemp)
    monkeypatch.setattr(mod_service, "_safe_modrinth_get", timeout)
    monkeypatch.setattr(mod_service, "safe_unlink", assert_closed_then_unlink)
    monkeypatch.setattr(mod_service.time, "sleep", lambda _delay: None)

    with pytest.raises(requests.exceptions.ConnectTimeout):
        mod_service._download_verified(
            "https://cdn.modrinth.com/data/example.jar",
            destination,
            hashes={},
            max_size=1024 * 1024,
        )

    assert cleanup_calls["count"] == 3
    assert not destination.exists()
    assert list((tmp_path / "mods").glob("*.part")) == []
