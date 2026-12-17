import hashlib
import json
from pathlib import Path

from core.integrity_check import verify_installation_integrity


def test_integrity_check_matches_release_manifest(tmp_path):
    payload = b"release file"
    (tmp_path / "app.bin").write_bytes(payload)
    manifest = {"schema": 1, "algorithm": "sha256", "files": {
        "app.bin": hashlib.sha256(payload).hexdigest()
    }}
    (tmp_path / "content").mkdir()
    (tmp_path / "content" / "integrity.json").write_text(json.dumps(manifest), encoding="utf-8")
    result = verify_installation_integrity(tmp_path)
    assert result["ok"] is True
    assert result["checked"] == 1


def test_integrity_check_detects_modified_file(tmp_path):
    (tmp_path / "app.bin").write_bytes(b"modified")
    (tmp_path / "content").mkdir()
    manifest = {"schema": 1, "algorithm": "sha256", "files": {
        "app.bin": hashlib.sha256(b"original").hexdigest()
    }}
    (tmp_path / "content" / "integrity.json").write_text(json.dumps(manifest), encoding="utf-8")
    result = verify_installation_integrity(tmp_path)
    assert result["ok"] is False
    assert "Контрольная сумма не совпадает" in result["problems"][0]


def test_integrity_check_never_creates_a_local_baseline(tmp_path):
    result = verify_installation_integrity(tmp_path)
    assert result["status"] == "missing_manifest"
    assert not (tmp_path / "content" / "integrity.json").exists()
