"""Small, testable helpers for installing official NeoForge client profiles.

The official LegacyInstaller expects a launcher-style game directory containing
launcher_profiles.json. Third-party launchers can provide a minimal profile file;
the installer's own processor pipeline still creates the version JSON and libraries.
"""
from __future__ import annotations

import ipaddress
import json
import re
import zipfile
from urllib.parse import urlsplit
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from packaging.version import InvalidVersion, Version

NEOFORGED_MAVEN = "https://maven.neoforged.net/releases/net/neoforged"
BMCLAPI_BASE = "https://bmclapi2.bangbang93.com"
BMCLAPI_MAVEN_MIRROR = f"{BMCLAPI_BASE}/maven/"


def is_trusted_neoforge_download_url(url: str) -> bool:
    """Accept HTTPS Maven endpoints and the documented CDN hosts BMCLAPI redirects to.

    BMCLAPI uses several edge hosts. The launcher validates each artifact against the
    SHA-1 embedded in the official NeoForge installer before moving it into libraries/.
    Unknown hosts, non-HTTPS redirects, credentials and custom ports remain rejected.
    """
    try:
        parsed = urlsplit(str(url or ""))
        port = parsed.port
    except ValueError:
        return False
    if parsed.scheme.lower() != "https" or parsed.username or parsed.password:
        return False
    if port not in (None, 443):
        return False
    host = (parsed.hostname or "").lower().rstrip(".")
    if host in {
        "maven.neoforged.net", "maven.minecraftforge.net",
        "bmclapi2.bangbang93.com", "bmclapi.bangbang93.com",
        "mirrors.ustc.edu.cn", "mirrors.qlu.edu.cn", "mirrors.cernet.edu.cn",
        "mirror.nyist.edu.cn", "bmclapi.lunar.cc",
    }:
        return True
    # BMCLAPI redirects through several CDN edge networks. Keep these patterns
    # narrowly scoped to provider-specific hostnames; do not trust arbitrary
    # subdomains or lookalike suffixes.
    if re.fullmatch(r"bmclapi(?:[0-9]+)?\.sakura\.sld\.tw", host):
        return True
    if re.fullmatch(r"bmclapi[0-9]*\.mcsw\.io", host):
        return True
    if re.fullmatch(r"[0-9]+\.bmclapi\.tianpao\.mini1\.vip", host):
        return True
    return False


_DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_PRIVATE_SUFFIXES = (".local", ".localhost", ".internal", ".lan", ".home", ".corp", ".intranet", ".arpa")


def is_safe_neoforge_redirect_target(url: str) -> bool:
    """Whether a *redirect target* from a trusted NeoForge origin may be followed.

    BMCLAPI hands out downloads from a constantly changing pool of CDN/university
    mirrors, so a hostname allow-list always lags behind (this is what kept
    producing "перенаправил на недоверенный адрес" for each new edge host).
    Safety therefore does not rest on the hostname: only HTTPS, no credentials,
    default port, a public DNS name (no IP literals or internal suffixes) are
    accepted, and every artifact is verified by hash/structure after download.
    """
    try:
        parsed = urlsplit(str(url or ""))
        port = parsed.port
    except ValueError:
        return False
    if parsed.scheme.lower() != "https" or parsed.username or parsed.password:
        return False
    if port not in (None, 443):
        return False
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host or len(host) > 253 or "." not in host or host == "localhost":
        return False
    try:
        ipaddress.ip_address(host)
        return False  # IP literals could point at the local network
    except ValueError:
        pass
    if host.endswith(_PRIVATE_SUFFIXES):
        return False
    return all(_DNS_LABEL.fullmatch(label) for label in host.split("."))


def is_allowed_neoforge_url(url: str, *, redirected: bool) -> bool:
    """Origin URLs must be on the strict list; redirect targets only need to be safe."""
    if is_trusted_neoforge_download_url(url):
        return True
    return bool(redirected and is_safe_neoforge_redirect_target(url))


def validate_neoforge_installer_archive(path: str | Path, minecraft_version: str, loader_version: str) -> None:
    """Structural check of a downloaded installer jar; raises ValueError when it is not the requested build."""
    try:
        with zipfile.ZipFile(path, "r") as archive:
            names = set(archive.namelist())
            profile_name = next((n for n in ("install_profile.json", "data/install_profile.json") if n in names), None)
            if profile_name is None:
                raise ValueError("в установщике нет install_profile.json")
            profile = json.loads(archive.read(profile_name).decode("utf-8-sig"))
    except (OSError, zipfile.BadZipFile, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"установщик NeoForge нельзя прочитать: {exc}") from exc
    if not isinstance(profile, dict):
        raise ValueError("install_profile.json имеет неверную структуру")
    declared_mc = str(profile.get("minecraft") or "").strip()
    if declared_mc and declared_mc != str(minecraft_version).strip():
        raise ValueError(f"установщик предназначен для Minecraft {declared_mc}, а нужен {minecraft_version}")
    tail = str(loader_version or "").strip().split("-")[-1]
    identity = " ".join(str(profile.get(key) or "") for key in ("version", "path", "profile"))
    if tail and str(profile.get("version") or "").strip() and tail not in identity:
        raise ValueError(f"установщик содержит другую сборку загрузчика (ожидалась {loader_version})")


def neoforge_bmclapi_list_url(minecraft_version: str) -> str:
    """BMCLAPI's documented list endpoint, scoped to one Minecraft version."""
    from urllib.parse import quote
    value = str(minecraft_version or "").strip()
    neoforge_maven_coordinates(value)  # validate before building a request URL
    return f"{BMCLAPI_BASE}/neoforge/list/{quote(value, safe='.') }"


def neoforge_bmclapi_metadata_url(minecraft_version: str) -> str:
    """BMCLAPI's Maven metadata endpoint for the correct NeoForge coordinate family."""
    artifact, _prefix = neoforge_maven_coordinates(minecraft_version)
    return (f"{BMCLAPI_BASE}/neoforge/meta/api/maven/details/releases/"
            f"net/neoforged/{artifact}")


def neoforge_bmclapi_installer_url(minecraft_version: str, loader_version: str) -> str:
    """BMCLAPI's official NeoForge installer redirect endpoint."""
    neoforge_installer_url(minecraft_version, loader_version)  # validates exact MC/version pairing
    from urllib.parse import quote
    return f"{BMCLAPI_BASE}/neoforge/version/{quote(str(loader_version), safe='.-')}/download/installer.jar"


def extract_neoforge_versions(payload: str | bytes, minecraft_version: str) -> list[str]:
    """Extract exact version strings from BMCLAPI's JSON metadata response."""
    if isinstance(payload, bytes):
        text = payload.decode("utf-8", errors="replace")
    else:
        text = str(payload or "")
    candidates: set[str] = set()
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError):
        parsed = None

    def collect(value):
        if isinstance(value, dict):
            for key, child in value.items():
                if isinstance(key, str):
                    candidates.add(key)
                collect(child)
        elif isinstance(value, list):
            for child in value:
                collect(child)
        elif isinstance(value, str):
            candidates.add(value.strip())

    if parsed is not None:
        if isinstance(parsed, list):
            for item in parsed:
                if not isinstance(item, dict):
                    continue
                mc = str(item.get("mcversion") or item.get("minecraftVersion") or "").strip()
                if mc and mc != str(minecraft_version).strip():
                    continue
                version = str(item.get("version") or "").strip()
                raw_version = str(item.get("rawVersion") or "").strip()
                if version:
                    candidates.add(version)
                if raw_version:
                    # Some legacy objects encode `1.20.1-47.1.12` in rawVersion.
                    prefix = str(minecraft_version).strip() + "-"
                    candidates.add(raw_version[len(prefix):] if raw_version.startswith(prefix) else raw_version)
        else:
            collect(parsed)
    # Some BMCLAPI metadata shapes embed version coordinates in strings or keys.
    candidates.update(re.findall(
        r"(?<![A-Za-z0-9])(?:1\.20\.1-)?[0-9]+\.[0-9]+(?:\.[0-9]+)+(?:[-+][A-Za-z0-9.]+)?",
        text,
    ))
    return filter_stable_neoforge_versions(minecraft_version, candidates)


def neoforge_maven_coordinates(minecraft_version: str) -> tuple[str, str]:
    """Return (artifact id, stable Maven version prefix) for a Minecraft version.

    NeoForge 1.20.1 was published under net.neoforged:forge with versions like
    1.20.1-47.1.106. Starting with MC 1.20.2 the coordinates use neoforge and
    the Minecraft major/minor pair (20.2, 21.1, 26.3, ...).
    """
    value = str(minecraft_version or "").strip()
    match = re.fullmatch(r"(?P<major>\d+)\.(?P<minor>\d+)(?:\.(?P<patch>\d+))?", value)
    if not match:
        raise ValueError(f"Неподдерживаемый формат версии Minecraft: {value or '(пусто)'}")

    major = int(match.group("major"))
    minor = int(match.group("minor"))
    patch = match.group("patch")

    if (major, minor, patch) == (1, 20, "1"):
        return "forge", "1.20.1-"

    # Legacy Minecraft numbering: 1.21.1 -> NeoForge 21.1.x.
    # Modern Minecraft numbering: 26.3 -> NeoForge 26.3.x.
    if major == 1:
        neo_major = minor
        neo_minor = int(patch) if patch is not None else 0
    else:
        neo_major = major
        neo_minor = minor
    return "neoforge", f"{neo_major}.{neo_minor}."


def filter_stable_neoforge_versions(minecraft_version: str, versions: Iterable[str]) -> list[str]:
    artifact, prefix = neoforge_maven_coordinates(minecraft_version)
    result: list[str] = []
    for raw in versions:
        version = str(raw or "").strip()
        if artifact == "forge":
            # The hyphen is the coordinate separator for 1.20.1, not a prerelease.
            if re.fullmatch(r"1\.20\.1-\d+(?:\.\d+)+", version):
                result.append(version)
        elif version.startswith(prefix) and "-" not in version and "+" not in version:
            result.append(version)

    def sort_key(value: str):
        numeric = value[len(prefix):] if artifact == "forge" else value
        try:
            return Version(numeric)
        except InvalidVersion:
            return Version("0")

    return sorted(set(result), key=sort_key, reverse=True)


def neoforge_installer_url(minecraft_version: str, loader_version: str) -> str:
    artifact, prefix = neoforge_maven_coordinates(minecraft_version)
    version = str(loader_version or "").strip()
    valid = (version.startswith(prefix) and bool(re.fullmatch(r"1\.20\.1-\d+(?:\.\d+)+", version))) if artifact == "forge" else (
        version.startswith(prefix) and "-" not in version and "+" not in version
    )
    if not valid:
        raise ValueError(f"NeoForge {version or '(не выбрана)'} не подходит для Minecraft {minecraft_version}.")
    from urllib.parse import quote
    safe_version = quote(version, safe=".-")
    return f"{NEOFORGED_MAVEN}/{artifact}/{safe_version}/{artifact}-{safe_version}-installer.jar"


def ensure_launcher_profiles(game_root: str | Path) -> tuple[Path, bool]:
    """Create a launcher_profiles.json containing a usable vanilla bootstrap profile.

    LegacyInstaller checks for at least one vanilla launcher profile. An empty
    ``profiles`` object is not enough and produces the familiar "run the launcher
    first" error. Existing user profiles are preserved; a temporary Fiercy profile
    is added only when no usable profile exists.
    """
    root = Path(game_root).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    path = root / "launcher_profiles.json"
    created = not path.exists()
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise RuntimeError(
                f"Файл {path} существует, но повреждён. Он не был перезаписан. "
                "Сделай резервную копию и исправь JSON, затем повтори установку NeoForge."
            ) from exc
        if not isinstance(data, dict):
            raise RuntimeError(f"Файл {path} должен содержать JSON-объект. Он не был изменён.")
    else:
        data = {}

    profiles = data.get("profiles")
    if profiles is None:
        profiles = {}
        data["profiles"] = profiles
    elif not isinstance(profiles, dict):
        raise RuntimeError(f"В файле {path} поле 'profiles' имеет неверный формат. Файл не изменён.")

    has_usable_profile = any(
        isinstance(profile, dict)
        and str(profile.get("name") or "").strip()
        and (str(profile.get("lastVersionId") or "").strip()
             or str(profile.get("type") or "").strip())
        for profile in profiles.values()
    )
    if not has_usable_profile:
        profile_id = "fiercylauncher-bootstrap"
        suffix = 2
        while profile_id in profiles:
            profile_id = f"fiercylauncher-bootstrap-{suffix}"
            suffix += 1
        now = datetime.now(timezone.utc).isoformat(timespec="seconds") + "Z"
        profiles[profile_id] = {
            "name": "FiercyLauncher",
            "type": "custom",
            "created": now,
            "lastUsed": now,
            "lastVersionId": "latest-release",
            "gameDir": str(root),
            "javaArgs": "",
        }
        data["selectedProfile"] = profile_id
    else:
        selected = str(data.get("selectedProfile") or "")
        if selected not in profiles:
            selected = next((key for key, value in profiles.items()
                             if isinstance(value, dict) and value.get("name")), "")
            if selected:
                data["selectedProfile"] = selected

    data.setdefault("settings", {})
    if not isinstance(data["settings"], dict):
        data["settings"] = {}
    data["version"] = max(3, int(data.get("version", 0) or 0))
    _atomic_json_write(path, data)
    return path, created


def _atomic_json_write(path: Path, payload: dict) -> None:
    temp = path.with_name(path.name + ".fiercy-tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


def find_installed_neoforge_version(
    game_root: str | Path, minecraft_version: str, loader_version: str
) -> str:
    """Find and validate the version JSON produced by the official installer."""
    versions_root = Path(game_root).expanduser().resolve() / "versions"
    expected_id = f"neoforge-{loader_version}"
    candidate_paths = []
    expected = versions_root / expected_id / f"{expected_id}.json"
    if expected.is_file():
        candidate_paths.append(expected)
    if versions_root.is_dir():
        discovered = []
        for json_path in versions_root.glob("*/*.json"):
            if json_path == expected or json_path in candidate_paths:
                continue
            folder_id = json_path.parent.name.lower()
            if ("neoforge" in folder_id or folder_id.startswith("forge-")) and (not loader_version or loader_version in folder_id):
                discovered.append(json_path)
        discovered.sort(key=lambda item: item.stat().st_mtime if item.exists() else 0, reverse=True)
        candidate_paths.extend(discovered)

    errors = []
    for path in candidate_paths:
        try:
            payload = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            errors.append(f"{path.parent.name}: повреждён JSON ({exc})")
            continue
        actual_id = str(payload.get("id") or path.parent.name)
        if actual_id != path.parent.name:
            errors.append(f"{path.parent.name}: id в JSON не совпадает с именем папки")
            continue
        inherited = str(payload.get("inheritsFrom") or "")
        main_class = str(payload.get("mainClass") or "")
        libraries = payload.get("libraries")
        if inherited != minecraft_version:
            errors.append(f"{actual_id}: inheritsFrom={inherited!r}, ожидалась {minecraft_version!r}")
            continue
        if not main_class or not isinstance(libraries, list):
            errors.append(f"{actual_id}: отсутствуют mainClass или libraries")
            continue
        return actual_id

    detail = "\n".join(errors[-5:])
    raise RuntimeError(
        f"NeoForge installer завершился, но корректный профиль для Minecraft {minecraft_version} "
        f"и NeoForge {loader_version} не найден в {versions_root}."
        + (f"\nПроверка: {detail}" if detail else "")
    )


def maven_artifact_path(descriptor: str) -> str:
    """Return the Maven repository path used by LegacyInstaller for an artifact.

    This mirrors ``Artifact.from`` exactly: the extension suffix is read from
    the last coordinate (which may be the classifier coordinate), not always
    from the version coordinate.
    """
    raw = str(descriptor or "").strip()
    parts = raw.split(":")
    if len(parts) < 3 or len(parts) > 4 or any(not item for item in parts[:3]):
        raise ValueError(f"Некорректный Maven artifact descriptor: {raw!r}")

    last = parts[-1]
    if "@" in last:
        last, extension = last.split("@", 1)
        parts[-1] = last
    else:
        extension = "jar"
    group, artifact, version = parts[:3]
    classifier = parts[3] if len(parts) == 4 else ""
    safe_component = re.compile(r"[A-Za-z0-9._+\-]+$")
    if (not version or any(part in {"", ".", ".."} for part in group.split("."))
            or not safe_component.fullmatch(group)
            or not safe_component.fullmatch(artifact)
            or not safe_component.fullmatch(version)
            or not safe_component.fullmatch(extension)
            or (classifier and not safe_component.fullmatch(classifier))):
        raise ValueError(f"Некорректный Maven artifact descriptor: {raw!r}")

    filename = f"{artifact}-{version}"
    if classifier:
        filename += f"-{classifier}"
    filename += f".{extension}"
    return f"{group.replace('.', '/')}/{artifact}/{version}/{filename}"


def neoforge_mirror_url(url: str, mirror_base: str = BMCLAPI_MAVEN_MIRROR) -> str | None:
    """Map the two NeoForge/Forge Maven hosts to BMCLAPI's Maven layout.

    LegacyInstaller's --mirror option is only stored as installer metadata in
    the upstream implementation; it does not rewrite Downloader URLs. The
    launcher therefore pre-populates verified artifacts in libraries/ instead.
    """
    parsed = urlsplit(str(url or ""))
    host = (parsed.hostname or "").lower().rstrip(".")
    if parsed.scheme != "https" or parsed.username or parsed.password:
        return None
    if host == "maven.neoforged.net":
        path = parsed.path.lstrip("/")
        if path.startswith("releases/"):
            path = path[len("releases/"):]
    elif host == "maven.minecraftforge.net":
        path = parsed.path.lstrip("/")
        if path.startswith("releases/"):
            path = path[len("releases/"):]
    else:
        return None
    if not path or any(part in {".", ".."} for part in path.split("/")):
        return None
    return mirror_base.rstrip("/") + "/" + path


def extract_neoforge_installer_libraries(installer_path: str | Path) -> list[dict]:
    """Read official installer_profile/version metadata and return Maven libraries.

    LegacyInstaller downloads install_profile.libraries and version.libraries
    before running processors. Pre-downloading these artifacts into the exact
    libraries/ paths makes its own SHA-1 check accept the cached mirror files,
    even on versions where --mirror does not rewrite the download URLs.
    """
    installer = Path(installer_path)
    try:
        with zipfile.ZipFile(installer, "r") as archive:
            names = set(archive.namelist())
            profile_name = next((name for name in ("install_profile.json", "data/install_profile.json")
                                 if name in names), None)
            if profile_name is None:
                profile_name = next((name for name in names if name.endswith("/install_profile.json")), None)
            if profile_name is None:
                raise ValueError("В установщике отсутствует install_profile.json.")
            profile = json.loads(archive.read(profile_name).decode("utf-8-sig"))
            if not isinstance(profile, dict):
                raise ValueError("install_profile.json имеет неверную структуру.")
            resource = str(profile.get("json") or "version.json").lstrip("/")
            version_name = resource if resource in names else next(
                (name for name in names if name.endswith("/" + resource)), None
            )
            version_payload = {}
            if version_name is not None:
                version_payload = json.loads(archive.read(version_name).decode("utf-8-sig"))
                if not isinstance(version_payload, dict):
                    raise ValueError("Встроенный version JSON имеет неверную структуру.")
    except (OSError, zipfile.BadZipFile, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Не удалось прочитать метаданные NeoForge installer: {exc}") from exc

    specs: dict[str, dict] = {}
    sources = (profile.get("libraries", []), version_payload.get("libraries", []))
    for libraries in sources:
        if not isinstance(libraries, list):
            continue
        for item in libraries:
            if not isinstance(item, dict):
                continue
            descriptor = str(item.get("name") or "").strip()
            downloads = item.get("downloads")
            artifact = downloads.get("artifact") if isinstance(downloads, dict) else None
            if not descriptor or not isinstance(artifact, dict):
                continue
            source_url = str(artifact.get("url") or "").strip()
            sha1 = str(artifact.get("sha1") or "").strip().lower()
            if not source_url:
                continue
            if not re.fullmatch(r"[0-9a-f]{40}", sha1):
                if neoforge_mirror_url(source_url, BMCLAPI_MAVEN_MIRROR):
                    raise ValueError(
                        f"Maven-зависимость NeoForge {descriptor} не содержит SHA-1; "
                        "её нельзя безопасно подготовить в локальном кэше перед запуском LegacyInstaller."
                    )
                continue
            relative = maven_artifact_path(descriptor)
            try:
                size = int(artifact.get("size") or 0)
            except (TypeError, ValueError):
                size = 0
            entry = {
                "name": descriptor,
                "path": relative,
                "url": source_url,
                "sha1": sha1,
                "size": max(0, size),
            }
            existing = specs.get(relative)
            if existing and existing["sha1"] != sha1:
                raise ValueError(f"В установщике конфликтуют SHA-1 одной библиотеки: {descriptor}")
            specs[relative] = entry
    return sorted(specs.values(), key=lambda entry: entry["path"].casefold())
