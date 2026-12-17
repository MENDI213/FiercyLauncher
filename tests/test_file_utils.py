from pathlib import Path

import pytest

from utils.file_utils import close_file_descriptor, safe_unlink


def test_safe_unlink_retries_transient_permission_error(tmp_path, monkeypatch):
    target = tmp_path / "locked.part"
    target.write_text("partial", encoding="utf-8")
    real_unlink = Path.unlink
    calls = {"count": 0}

    def flaky_unlink(self, *args, **kwargs):
        if self == target and calls["count"] < 2:
            calls["count"] += 1
            raise PermissionError("simulated WinError 32")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", flaky_unlink)
    assert safe_unlink(target, attempts=4, initial_delay=0) is True
    assert calls["count"] == 2
    assert not target.exists()


def test_safe_unlink_reports_locked_file_without_raising(tmp_path, monkeypatch):
    target = tmp_path / "locked.part"
    target.write_text("partial", encoding="utf-8")

    def always_locked(self, *args, **kwargs):
        if self == target:
            raise PermissionError("simulated WinError 32")
        return Path.unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", always_locked)
    assert safe_unlink(target, attempts=2, initial_delay=0) is False
    assert target.exists()


def test_close_file_descriptor_closes_handle_before_cleanup(tmp_path):
    import os

    target = tmp_path / "open.part"
    fd = os.open(target, os.O_CREAT | os.O_WRONLY, 0o600)
    close_file_descriptor(fd)
    with pytest.raises(OSError):
        os.fstat(fd)
    assert safe_unlink(target) is True
