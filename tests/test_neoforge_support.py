import json
import zipfile
from pathlib import Path

import pytest

from core.neoforge_support import (
    ensure_launcher_profiles,
    filter_stable_neoforge_versions,
    find_installed_neoforge_version,
    neoforge_installer_url,
    neoforge_maven_coordinates,
    neoforge_bmclapi_list_url,
    neoforge_bmclapi_installer_url,
    extract_neoforge_versions,
    maven_artifact_path,
    neoforge_mirror_url,
    extract_neoforge_installer_libraries,
    is_trusted_neoforge_download_url,
    is_safe_neoforge_redirect_target,
    is_allowed_neoforge_url,
    validate_neoforge_installer_archive,
)


def test_modern_legacy_minecraft_version_mapping():
    assert neoforge_maven_coordinates("1.21.1") == ("neoforge", "21.1.")
    assert neoforge_maven_coordinates("1.20.4") == ("neoforge", "20.4.")
    assert neoforge_maven_coordinates("26.3") == ("neoforge", "26.3.")
    assert neoforge_maven_coordinates("1.20.1") == ("forge", "1.20.1-")


def test_neoforge_stable_versions_for_minecraft_26_3():
    versions = [
        "26.3.0.0-beta", "26.3.0.75", "26.3.0.76", "26.3.0.115",
        "26.2.0.95", "26.3.0.116-beta",
    ]
    assert filter_stable_neoforge_versions("26.3", versions) == [
        "26.3.0.115", "26.3.0.76", "26.3.0.75",
    ]


def test_neoforge_stable_versions_for_1_21_1():
    versions = ["21.1.267", "21.1.228", "21.1.300-beta", "21.2.1"]
    assert filter_stable_neoforge_versions("1.21.1", versions) == ["21.1.267", "21.1.228"]


def test_1_20_1_uses_legacy_forge_maven_coordinate():
    versions = ["1.20.1-47.1.106", "1.20.1-47.1.105", "1.20.1-47.1.107-beta", "20.1.2"]
    assert filter_stable_neoforge_versions("1.20.1", versions) == [
        "1.20.1-47.1.106", "1.20.1-47.1.105",
    ]
    assert neoforge_installer_url("1.20.1", "1.20.1-47.1.106").endswith(
        "/forge/1.20.1-47.1.106/forge-1.20.1-47.1.106-installer.jar"
    )


def test_installer_url_uses_official_neoforge_maven():
    url = neoforge_installer_url("1.21.1", "21.1.267")
    assert url == (
        "https://maven.neoforged.net/releases/net/neoforged/neoforge/"
        "21.1.267/neoforge-21.1.267-installer.jar"
    )


def test_modern_minecraft_installer_url_uses_the_versioned_neoforge_artifact():
    assert neoforge_installer_url("26.3", "26.3.0.76").endswith(
        "/neoforge/26.3.0.76/neoforge-26.3.0.76-installer.jar"
    )


def test_minimal_launcher_profiles_is_created_and_preserved(tmp_path: Path):
    path, created = ensure_launcher_profiles(tmp_path)
    data = json.loads(path.read_text("utf-8"))
    assert created is True
    assert "fiercylauncher-bootstrap" in data["profiles"]
    assert data["selectedProfile"] == "fiercylauncher-bootstrap"
    assert data["profiles"]["fiercylauncher-bootstrap"]["lastVersionId"] == "latest-release"
    assert data["version"] == 3
    data["profiles"]["existing"] = {"name": "Existing", "type": "custom", "lastVersionId": "1.21.1"}
    path.write_text(json.dumps(data), "utf-8")

    second_path, created_again = ensure_launcher_profiles(tmp_path)
    assert second_path == path
    assert created_again is False
    stored = json.loads(path.read_text("utf-8"))
    assert stored["profiles"]["existing"]["name"] == "Existing"
    assert "fiercylauncher-bootstrap" in stored["profiles"]


def test_does_not_overwrite_corrupted_launcher_profiles(tmp_path: Path):
    path = tmp_path / "launcher_profiles.json"
    original = "{not valid json"
    path.write_text(original, "utf-8")
    with pytest.raises(RuntimeError, match="повреждён"):
        ensure_launcher_profiles(tmp_path)
    assert path.read_text("utf-8") == original


def test_installed_profile_is_validated_against_selected_minecraft(tmp_path: Path):
    version_id = "neoforge-21.1.267"
    version_dir = tmp_path / "versions" / version_id
    version_dir.mkdir(parents=True)
    (version_dir / f"{version_id}.json").write_text(json.dumps({
        "id": version_id,
        "inheritsFrom": "1.21.1",
        "mainClass": "cpw.mods.bootstraplauncher.BootstrapLauncher",
        "libraries": [{"name": "net.neoforged:neoforge:21.1.267"}],
    }), "utf-8")
    assert find_installed_neoforge_version(tmp_path, "1.21.1", "21.1.267") == version_id
    with pytest.raises(RuntimeError, match="Minecraft 1.20.1"):
        find_installed_neoforge_version(tmp_path, "1.20.1", "21.1.267")


def test_bmclapi_neoforge_endpoints_are_version_scoped():
    assert neoforge_bmclapi_list_url("1.21.1").endswith("/neoforge/list/1.21.1")
    assert neoforge_bmclapi_installer_url("1.21.1", "21.1.268").endswith(
        "/neoforge/version/21.1.268/download/installer.jar"
    )


def test_bmclapi_neoforge_list_extracts_only_matching_minecraft_version():
    payload = json.dumps([
        {"rawVersion": "21.1.268", "version": "21.1.268", "mcversion": "1.21.1"},
        {"rawVersion": "20.4.237", "version": "20.4.237", "mcversion": "1.20.4"},
        {"rawVersion": "21.1.269-beta", "version": "21.1.269-beta", "mcversion": "1.21.1"},
    ])
    assert extract_neoforge_versions(payload, "1.21.1") == ["21.1.268"]


def test_maven_artifact_path_matches_legacy_installer_layout():
    assert maven_artifact_path("net.neoforged:neoforge:21.1.268:universal") == (
        "net/neoforged/neoforge/21.1.268/neoforge-21.1.268-universal.jar"
    )
    assert maven_artifact_path("net.neoforged:neoform:1.21.1-20240808.144430@zip") == (
        "net/neoforged/neoform/1.21.1-20240808.144430/neoform-1.21.1-20240808.144430.zip"
    )
    assert maven_artifact_path("net.example:sample:1.2.3:all@zip") == (
        "net/example/sample/1.2.3/sample-1.2.3-all.zip"
    )


def test_maven_artifact_path_rejects_traversal():
    import pytest
    with pytest.raises(ValueError):
        maven_artifact_path("net..evil:payload:1.0")


def test_neoforge_and_forge_maven_urls_rewrite_to_bmclapi_layout():
    assert neoforge_mirror_url(
        "https://maven.neoforged.net/releases/net/neoforged/neoforge/21.1.268/neoforge-21.1.268.jar"
    ) == (
        "https://bmclapi2.bangbang93.com/maven/net/neoforged/neoforge/21.1.268/neoforge-21.1.268.jar"
    )
    assert neoforge_mirror_url(
        "https://maven.minecraftforge.net/net/minecraftforge/forge/1.21.1-52.1.2/forge-1.21.1-52.1.2-installer.jar"
    ) == (
        "https://bmclapi2.bangbang93.com/maven/net/minecraftforge/forge/1.21.1-52.1.2/forge-1.21.1-52.1.2-installer.jar"
    )
    assert neoforge_mirror_url("https://repo.maven.apache.org/maven2/org/example/a.jar") is None


def test_extract_neoforge_installer_libraries_from_embedded_json(tmp_path: Path):
    installer = tmp_path / "sample-installer.jar"
    profile = {
        "spec": 1,
        "json": "/version.json",
        "libraries": [{
            "name": "net.neoforged.installertools:installertools:2.1.2",
            "downloads": {"artifact": {
                "url": "https://maven.neoforged.net/releases/net/neoforged/installertools/installertools/2.1.2/installertools-2.1.2.jar",
                "sha1": "a" * 40, "size": 1234
            }}
        }],
    }
    version = {
        "id": "neoforge-21.1.268",
        "libraries": [{
            "name": "net.neoforged:neoforge:21.1.268:universal",
            "downloads": {"artifact": {
                "url": "https://maven.neoforged.net/releases/net/neoforged/neoforge/21.1.268/neoforge-21.1.268-universal.jar",
                "sha1": "b" * 40, "size": 5678
            }}
        }]
    }
    with zipfile.ZipFile(installer, "w") as archive:
        archive.writestr("install_profile.json", json.dumps(profile))
        archive.writestr("version.json", json.dumps(version))
    entries = extract_neoforge_installer_libraries(installer)
    assert len(entries) == 2
    by_name = {item["name"]: item for item in entries}
    assert by_name["net.neoforged.installertools:installertools:2.1.2"]["path"] == (
        "net/neoforged/installertools/installertools/2.1.2/installertools-2.1.2.jar"
    )
    assert by_name["net.neoforged:neoforge:21.1.268:universal"]["sha1"] == "b" * 40


def test_neoforge_prefetch_refuses_mirrorable_library_without_sha1(tmp_path: Path):
    installer = tmp_path / "missing-sha-installer.jar"
    profile = {
        "spec": 1,
        "json": "/version.json",
        "libraries": [{
            "name": "net.neoforged:neoforge:21.1.268:universal",
            "downloads": {"artifact": {
                "url": "https://maven.neoforged.net/releases/net/neoforged/neoforge/21.1.268/neoforge-21.1.268-universal.jar",
                "size": 1234,
            }},
        }],
    }
    with zipfile.ZipFile(installer, "w") as archive:
        archive.writestr("install_profile.json", json.dumps(profile))
        archive.writestr("version.json", json.dumps({"id": "neoforge-21.1.268", "libraries": []}))
    with pytest.raises(ValueError, match="не содержит SHA-1"):
        extract_neoforge_installer_libraries(installer)


def test_trusted_neoforge_mirror_cdn_redirect_hosts():
    assert is_trusted_neoforge_download_url(
        "https://mirrors.ustc.edu.cn/maven/net/neoforged/neoforge/21.1.268/neoforge-21.1.268.jar"
    )
    assert is_trusted_neoforge_download_url(
        "https://bmclapi22.sakura.sld.tw/maven/net/neoforged/neoforge/21.1.268/neoforge-21.1.268.jar"
    )
    assert is_trusted_neoforge_download_url(
        "https://bmclapi.sakura.sld.tw/maven/net/neoforged/neoforge/21.1.268/neoforge-21.1.268.jar"
    )
    assert is_trusted_neoforge_download_url(
        "https://bmclapi.lunar.cc/maven/net/neoforged/neoforge/21.1.268/neoforge-21.1.268.jar"
    )


def test_untrusted_or_insecure_neoforge_redirect_hosts_are_rejected():
    assert not is_trusted_neoforge_download_url("http://mirrors.ustc.edu.cn/file.jar")
    assert not is_trusted_neoforge_download_url("https://example.com/file.jar")
    assert not is_trusted_neoforge_download_url("https://bmclapi22.sakura.sld.tw:8443/file.jar")
    assert not is_trusted_neoforge_download_url("https://user@mirrors.ustc.edu.cn/file.jar")
    assert not is_trusted_neoforge_download_url("https://mirrors.ustc.edu.cn:bad/file.jar")


def test_trusts_exact_qlu_bmclapi_mirror_host():
    assert is_trusted_neoforge_download_url("https://mirrors.qlu.edu.cn/bmclapi/net/neoforged/neoform.zip")
    assert not is_trusted_neoforge_download_url("https://untrusted.mirrors.qlu.edu.cn/bmclapi/file.jar")


def test_trusts_exact_cernet_bmclapi_redirect_host():
    assert is_trusted_neoforge_download_url("https://mirrors.cernet.edu.cn/bmclapi/net/neoforged/neoforge/21.1.268/neoforge-21.1.268-installer.jar")
    assert not is_trusted_neoforge_download_url("https://untrusted.mirrors.cernet.edu.cn/bmclapi/file.jar")


def test_trusts_exact_nyist_bmclapi_redirect_host():
    assert is_trusted_neoforge_download_url("https://mirror.nyist.edu.cn/bmclapi/net/neoforged/neoforge/21.1.268/neoforge-21.1.268-installer.jar")
    assert not is_trusted_neoforge_download_url("https://fake.mirror.nyist.edu.cn/bmclapi/file.jar")


@pytest.mark.parametrize("host", [
    "bmclapi3.mcsw.io",
    "bmclapi6.mcsw.io",
    "3.bmclapi.tianpao.mini1.vip",
    "mirrors.cernet.edu.cn",
    "mirror.nyist.edu.cn",
])
def test_trusts_current_bmclapi_edge_hosts(host):
    assert is_trusted_neoforge_download_url(f"https://{host}/maven/example.jar")


@pytest.mark.parametrize("host", [
    "bmclapi3.mcsw.io.attacker.example",
    "bmclapi3-mcsw.io",
    "evilbmclapi3.mcsw.io",
    "mcsw.io",
    "3.bmclapi.tianpao.mini1.vip.attacker.example",
])
def test_rejects_bmclapi_edge_lookalikes(host):
    assert not is_trusted_neoforge_download_url(f"https://{host}/maven/example.jar")


@pytest.mark.parametrize("url", [
    "https://mirrors.cernet.edu.cn/bmclapi/net/neoforged/neoforge/21.1.268/x.jar",
    "https://mirror.nyist.edu.cn/bmclapi/x.jar",
    "https://bmclapi3.mcsw.io/x.jar",
    "https://some-new-edge-42.example-cdn.net/bmclapi/x.jar",
])
def test_any_public_https_host_is_accepted_as_a_redirect_target(url):
    assert is_safe_neoforge_redirect_target(url)
    assert is_allowed_neoforge_url(url, redirected=True)


@pytest.mark.parametrize("url", [
    "http://mirror.example.com/x.jar",
    "https://user:pw@mirror.example.com/x.jar",
    "https://mirror.example.com:8443/x.jar",
    "https://127.0.0.1/x.jar",
    "https://192.168.1.10/x.jar",
    "https://[::1]/x.jar",
    "https://localhost/x.jar",
    "https://router.local/x.jar",
    "https://printer.lan/x.jar",
    "https://nodot/x.jar",
    "file:///etc/passwd",
])
def test_unsafe_redirect_targets_are_rejected(url):
    assert not is_safe_neoforge_redirect_target(url)
    assert not is_allowed_neoforge_url(url, redirected=True)


def test_arbitrary_hosts_are_not_accepted_as_the_first_request():
    assert not is_allowed_neoforge_url("https://mirror.example.com/x.jar", redirected=False)
    assert is_allowed_neoforge_url("https://bmclapi2.bangbang93.com/neoforge/version/21.1.268/download/installer.jar",
                                   redirected=False)


def _write_installer(path: Path, profile: dict) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("install_profile.json", json.dumps(profile))
    return path


def test_installer_archive_matching_the_requested_build_passes(tmp_path: Path):
    jar = _write_installer(tmp_path / "ok.jar", {"minecraft": "1.21.1", "version": "neoforge-21.1.268"})
    validate_neoforge_installer_archive(jar, "1.21.1", "21.1.268")


def test_installer_for_another_minecraft_or_build_is_rejected(tmp_path: Path):
    wrong_mc = _write_installer(tmp_path / "mc.jar", {"minecraft": "1.20.4", "version": "neoforge-21.1.268"})
    with pytest.raises(ValueError, match="Minecraft"):
        validate_neoforge_installer_archive(wrong_mc, "1.21.1", "21.1.268")
    wrong_build = _write_installer(tmp_path / "build.jar", {"minecraft": "1.21.1", "version": "neoforge-21.1.100"})
    with pytest.raises(ValueError, match="другую сборку"):
        validate_neoforge_installer_archive(wrong_build, "1.21.1", "21.1.268")


def test_installer_without_profile_or_not_a_zip_is_rejected(tmp_path: Path):
    empty = tmp_path / "empty.jar"
    with zipfile.ZipFile(empty, "w") as archive:
        archive.writestr("readme.txt", "x")
    with pytest.raises(ValueError, match="install_profile"):
        validate_neoforge_installer_archive(empty, "1.21.1", "21.1.268")
    bogus = tmp_path / "bogus.jar"
    bogus.write_bytes(b"<html>blocked</html>")
    with pytest.raises(ValueError):
        validate_neoforge_installer_archive(bogus, "1.21.1", "21.1.268")


def test_legacy_forge_style_1_20_1_build_is_matched_by_its_numeric_tail(tmp_path: Path):
    jar = _write_installer(tmp_path / "legacy.jar", {"minecraft": "1.20.1", "version": "1.20.1-forge-47.1.106"})
    validate_neoforge_installer_archive(jar, "1.20.1", "1.20.1-47.1.106")
