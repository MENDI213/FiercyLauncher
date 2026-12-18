"""Источники каталога, ключи, безопасные ссылки, подпись релизов, сервер."""
import base64
import json
import socket
import threading

import pytest

from config import api_keys
from core.release_signature import verify
from core.repository import curseforge as cf
from core.repository import fiercy_site as fy
from core.repository import ftb
from core.repository.registry import SOURCES, source_of, strip_prefix
from core.server_status import _varint, ping
from utils.safe_links import is_safe_external_url


class FakeResponse:
    def __init__(self, payload, status=200):
        self._payload, self.status_code = payload, status

    def json(self):
        return self._payload


class FakeSession:
    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def get(self, url, params=None, headers=None, timeout=None, allow_redirects=True):
        self.calls.append((url, params, headers))
        for suffix, response in self.routes.items():
            if url.endswith(suffix):
                return response
        return FakeResponse({}, 404)


def test_curseforge_search_normalizes_projects_and_sends_key():
    item = {"id": 306612, "slug": "jei", "name": "Just Enough Items", "summary": "Recipes", "downloadCount": 9,
            "thumbsUpCount": 3, "authors": [{"name": "mezz"}], "logo": {"thumbnailUrl": "https://media.forgecdn.net/a.png"},
            "categories": [{"name": "Utility"}], "allowModDistribution": True, "links": {"websiteUrl": "https://x"}}
    session = FakeSession({"/mods/search": FakeResponse({"data": [item], "pagination": {"totalCount": 1}})})
    client = cf.CurseForgeClient(api_key="a" * 20, session=session)
    result = client.search("jei", "mod", "1.21.1", "neoforge", "downloads", 0, 24)
    assert result["total_hits"] == 1
    project = result["results"][0]
    assert project["project_id"] == "cf-306612" and project["source"] == "curseforge"
    _url, params, headers = session.calls[0]
    assert headers["x-api-key"] == "a" * 20 and params["modLoaderType"] == 6 and params["classId"] == 6


def test_curseforge_requires_key():
    with pytest.raises(cf.CurseForgeError):
        cf.CurseForgeClient(api_key="", proxy="")


def test_restricted_files_are_not_downloaded_through_workarounds():
    session = FakeSession({"/download-url": FakeResponse({"data": None})})
    client = cf.CurseForgeClient(api_key="a" * 20, session=session)
    with pytest.raises(cf.RestrictedFile):
        client.download_url(1, {"id": 2, "downloadUrl": None}, "Mod", "https://curseforge.com/x")


def test_download_url_must_be_forgecdn_https():
    client = cf.CurseForgeClient(api_key="a" * 20, session=FakeSession({}))
    assert client.download_url(1, {"id": 2, "downloadUrl": "https://edge.forgecdn.net/files/1/2/a.jar"})
    for bad in ("http://edge.forgecdn.net/a.jar", "https://evil.example/a.jar", "https://forgecdn.net.evil.io/a.jar"):
        with pytest.raises(cf.CurseForgeError):
            client.download_url(1, {"id": 2, "downloadUrl": bad})


def test_pick_files_prefers_release_and_matching_loader():
    files = [{"id": 1, "gameVersions": ["1.21.1", "Fabric"], "releaseType": 1, "fileDate": "2025"},
             {"id": 2, "gameVersions": ["1.21.1", "NeoForge"], "releaseType": 2, "fileDate": "2026"},
             {"id": 3, "gameVersions": ["1.21.1", "NeoForge"], "releaseType": 1, "fileDate": "2024"}]
    assert [f["id"] for f in cf.pick_files(files, "1.21.1", "neoforge")] == [3, 2]


def test_html_description_is_sanitized():
    out = cf.html_to_markdown('<script>alert(1)</script><p>Hi <a href="https://ok.io">link</a></p><img src="x"><a href="javascript:evil()">bad</a>')
    assert "script" not in out and "<" not in out and "[link](https://ok.io)" in out and "javascript" not in out.replace("bad", "")


def test_file_hash_parsing():
    assert cf.file_hashes({"hashes": [{"value": "a" * 40, "algo": 1}, {"value": "zz", "algo": 1}]}) == {"sha1": "a" * 40}


def test_source_registry_prefixes():
    assert source_of("cf-12") == "curseforge" and source_of("fy-pack") == "fiercy" and source_of("ftb-12") == "ftb" and source_of("AABBCCDD") == "modrinth"
    assert strip_prefix("cf-12") == "12" and strip_prefix("ftb-12") == "12" and set(SOURCES) == {"modrinth", "curseforge", "fiercy", "ftb"}


def test_fiercy_manifest_paths_cannot_escape():
    for bad in ("../x.jar", "/etc/passwd", "mods/../../x", "config/a.jar", "C:\\x"):
        with pytest.raises(fy.SiteError):
            fy.safe_relative(bad, ("mods",))
    assert str(fy.safe_relative("mods/a.jar", ("mods",))) == "mods/a.jar"


def test_fiercy_file_urls_must_stay_on_api_host():
    client = fy.SiteClient("https://api.fiercy.example", session=FakeSession({}))
    assert client.file_url("/files/a.jar").startswith("https://api.fiercy.example/")
    with pytest.raises(fy.SiteError):
        client.file_url("https://evil.example/a.jar")
    with pytest.raises(fy.SiteError):
        fy.SiteClient("http://insecure.example")


def test_safe_links_allow_only_public_https():
    assert is_safe_external_url("https://modrinth.com/mod/x")
    for bad in ("http://modrinth.com", "file:///C:/Windows/System32/calc.exe", "javascript:alert(1)",
                "https://localhost/x", "https://127.0.0.1/x", "https://192.168.0.5/x", "https://user:pw@site.io/x",
                "smb://host/share", "https://intranet/x"):
        assert not is_safe_external_url(bad), bad


def test_api_key_validation_and_masking():
    assert api_keys.valid_key("09d8f4cd-9836-4dad-a7aa-96a4c5cd3b37")
    assert not api_keys.valid_key("short") and not api_keys.valid_key("a b" * 10)
    assert "d8f4cd" not in api_keys.mask("09d8f4cd-9836-4dad-a7aa-96a4c5cd3b37")


def test_release_signature_roundtrip():
    from cryptography.hazmat.primitives import serialization as s
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    key = Ed25519PrivateKey.generate()
    pub = base64.b64encode(key.public_key().public_bytes(s.Encoding.Raw, s.PublicFormat.Raw)).decode()
    message = b"deadbeef  FiercyLauncher-win64.zip\n"
    sig = base64.b64encode(key.sign(message)).decode()
    assert verify(message, sig, pub)
    assert not verify(message + b"!", sig, pub) and not verify(message, sig, "") and not verify(message, "bad", pub)


def test_server_ping_parses_status_and_rejects_garbage():
    def serve(holder, body):
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        holder.append(srv.getsockname()[1])
        conn, _ = srv.accept()
        conn.recv(200)
        conn.sendall(body())
        conn.close()
        srv.close()

    def good():
        raw = json.dumps({"version": {"name": "1.21.1"}, "players": {"online": 5, "max": 50},
                          "description": {"text": "Fiercy"}}).encode()
        packet = _varint(0) + _varint(len(raw)) + raw
        return _varint(len(packet)) + packet

    port = []
    threading.Thread(target=serve, args=(port, good), daemon=True).start()
    while not port:
        pass
    status = ping("127.0.0.1", port[0])
    assert status["online"] == 5 and status["max"] == 50 and status["version"] == "1.21.1"

    port2 = []
    threading.Thread(target=serve, args=(port2, lambda: _varint(10_000_000) + b"x"), daemon=True).start()
    while not port2:
        pass
    from core.server_status import StatusError
    with pytest.raises(StatusError):
        ping("127.0.0.1", port2[0])


def test_server_config_domain_can_be_closed_remotely_and_admin_ip_is_separate():
    from config.server_config import format_address, server_info
    open_info = server_info({})
    assert open_info["host"].lower() == "fiercysisi.wellduck.org" and open_info["enabled"]
    closed = server_info({"enabled": False})
    assert closed["enabled"] is False
    assert format_address("a.b", 25565) == "a.b" and format_address("a.b", 1234) == "a.b:1234"
    assert server_info({"host": "bad host!"})["enabled"] is False


def test_dangerous_jvm_flags_are_rejected():
    from core.launch_tuning import merge_jvm_arguments
    for bad in ("-agentpath:C:/x.dll", "-XX:OnError=calc.exe", "-Xbootclasspath/a:x.jar"):
        with pytest.raises(ValueError):
            merge_jvm_arguments([], bad)


def test_release_packaging_keeps_new_packages_but_not_secrets():
    import package_release
    names = set()
    for path in package_release.ROOT.joinpath("config").iterdir():
        names.add(path.name)
    assert "api_keys.py" in names
    source = (package_release.ROOT / "package_release.py").read_text(encoding="utf-8")
    assert "secrets.local.json" in source and "server.local.json" in source


def test_ftb_public_search_and_pack_normalization():
    session = FakeSession({
        "/search/12": FakeResponse({"packs": [12, "13", {"id": 14}, "bad"], "total": 4}),
        "/12": FakeResponse({"id": 12, "name": "FTB Test", "description": "A test pack", "type": "Modpack",
                             "versions": [{"id": 100, "name": "1.0.0"}]}),
    })
    client = ftb.FTBClient(session=session)
    ids, total = client.search_ids("test", 12)
    assert ids == [12, 13, 14] and total == 4
    project = ftb.normalize_pack(client.pack(12))
    assert project["project_id"] == "ftb-12"
    assert project["source"] == "ftb" and project["project_type"] == "modpack"
    assert project["title"] == "FTB Test"


def test_ftb_target_mapping_supports_neoforge():
    targets = ftb.parse_targets([
        {"type": "game", "name": "minecraft", "version": "1.21.1"},
        {"type": "modloader", "name": "neoforge", "version": "21.1.268"},
        {"type": "runtime", "name": "java", "version": "21"},
    ])
    assert targets == {"minecraft_version": "1.21.1", "loader": "neoforge",
                       "loader_version": "21.1.268", "java_version": "21"}


def test_ftb_search_requires_four_characters():
    with pytest.raises(ftb.FTBError, match="минимум 4 символа"):
        ftb.FTBClient().search_ids("abc")


def test_ftb_normalization_tolerates_non_numeric_download_counter():
    normalized = ftb.normalize_pack({"id": 88, "name": "Test Pack", "downloads": "unknown"})
    assert normalized["downloads"] == 0
