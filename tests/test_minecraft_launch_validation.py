import hashlib
import json
import os
import zipfile
from pathlib import Path

import pytest

from minecraft_launch_validation import (
    MinecraftLaunchValidationError,
    resolve_minecraft_client_artifact,
    verify_launch_classpath,
    verify_minecraft_client_artifact,
)


def _write_profile(root: Path, version_id: str = "neoforge-21.1.268") -> Path:
    parent_id = "1.21.1"
    parent_dir = root / "versions" / parent_id
    parent_dir.mkdir(parents=True)
    jar_dir = root / "versions" / version_id
    jar_dir.mkdir(parents=True)
    jar_path = jar_dir / f"{version_id}.jar"
    with zipfile.ZipFile(jar_path, "w") as archive:
        archive.writestr("client-placeholder.txt", "valid test archive")

    digest = hashlib.sha1(jar_path.read_bytes()).hexdigest()
    parent = {
        "id": parent_id,
        "type": "release",
        "downloads": {"client": {"sha1": digest, "url": "https://example.invalid/client.jar"}},
        "libraries": [],
    }
    (parent_dir / f"{parent_id}.json").write_text(json.dumps(parent), "utf-8")
    profile = {
        "id": version_id,
        "inheritsFrom": parent_id,
        "mainClass": "cpw.mods.bootstraplauncher.BootstrapLauncher",
        "libraries": [],
    }
    profile_path = jar_dir / f"{version_id}.json"
    profile_path.write_text(json.dumps(profile), "utf-8")
    return jar_path


def test_resolves_and_verifies_inherited_client_jar(tmp_path: Path):
    jar_path = _write_profile(tmp_path)
    artifact = resolve_minecraft_client_artifact(tmp_path, "neoforge-21.1.268")
    assert artifact.path == jar_path
    assert artifact.parent_version == "1.21.1"
    assert verify_minecraft_client_artifact(tmp_path, "neoforge-21.1.268") == artifact


def test_missing_client_jar_is_not_hidden_by_existing_version_json(tmp_path: Path):
    jar_path = _write_profile(tmp_path)
    jar_path.unlink()
    with pytest.raises(MinecraftLaunchValidationError, match="Клиентский JAR не найден"):
        verify_minecraft_client_artifact(tmp_path, "neoforge-21.1.268")


def test_wrong_client_jar_checksum_is_rejected(tmp_path: Path):
    jar_path = _write_profile(tmp_path)
    jar_path.write_bytes(b"not the Mojang client")
    with pytest.raises(MinecraftLaunchValidationError, match="SHA-1"):
        verify_minecraft_client_artifact(tmp_path, "neoforge-21.1.268")


def test_client_jar_must_be_present_in_actual_java_classpath(tmp_path: Path):
    jar_path = _write_profile(tmp_path)
    artifact = verify_minecraft_client_artifact(tmp_path, "neoforge-21.1.268")
    library = tmp_path / "libraries" / "example.jar"
    library.parent.mkdir(parents=True)
    library.write_bytes(b"library")
    classpath = os.pathsep.join((str(library), str(jar_path)))
    verify_launch_classpath(["java", "-cp", classpath, "Main"], artifact)


def test_missing_classpath_entry_fails_before_launch(tmp_path: Path):
    jar_path = _write_profile(tmp_path)
    artifact = verify_minecraft_client_artifact(tmp_path, "neoforge-21.1.268")
    classpath = os.pathsep.join((str(jar_path), str(tmp_path / "missing.jar")))
    with pytest.raises(MinecraftLaunchValidationError, match="отсутствует 1"):
        verify_launch_classpath(["java", "-cp", classpath, "Main"], artifact)


def test_client_jar_missing_from_classpath_is_reported(tmp_path: Path):
    jar_path = _write_profile(tmp_path)
    artifact = verify_minecraft_client_artifact(tmp_path, "neoforge-21.1.268")
    library = tmp_path / "library.jar"
    library.write_bytes(b"library")
    with pytest.raises(MinecraftLaunchValidationError, match="не включил его"):
        verify_launch_classpath(["java", "-cp", str(library), "Main"], artifact)
