"""Locate and configure a trusted CA bundle for HTTPS without weakening TLS.

PyInstaller onedir applications are stored under ``_internal``.  A one-file
FiercySetup.exe may launch the onedir launcher while the setup's temporary
``_MEI...`` directory still exists.  Windows copies the setup's environment to
the child process; that temporary CA path becomes invalid as soon as setup exits.
We therefore reject CA overrides from a *different* PyInstaller extraction dir.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path


_MIN_BUNDLE_SIZE = 2_048
_MAX_BUNDLE_SIZE = 5 * 1024 * 1024
_MEIPASS_DIR = re.compile(r"^_MEI[0-9]+$", re.IGNORECASE)


def _is_valid_bundle(path: Path) -> bool:
    try:
        if path.is_symlink() or not path.is_file():
            return False
        size = path.stat().st_size
        if not _MIN_BUNDLE_SIZE <= size <= _MAX_BUNDLE_SIZE:
            return False
        data = path.read_bytes()
    except OSError:
        return False
    if b"-----BEGIN PRIVATE KEY-----" in data or b"-----BEGIN RSA PRIVATE KEY-----" in data:
        return False
    return b"-----BEGIN CERTIFICATE-----" in data and b"-----END CERTIFICATE-----" in data



def is_valid_ca_bundle(path: str | Path) -> bool:
    """Public validation helper for the installer before launching the app."""
    return _is_valid_bundle(Path(path))

def _active_meipass_root(meipass: str | Path | None = None) -> Path | None:
    candidate = meipass if meipass is not None else getattr(sys, "_MEIPASS", None)
    if not candidate:
        return None
    try:
        return Path(candidate).expanduser().resolve()
    except OSError:
        return Path(candidate).expanduser()


def _is_stale_meipass_bundle(path: Path, active_root: Path | None) -> bool:
    """Return True for a certifi file inside another process's _MEI temp dir."""
    try:
        resolved = path.expanduser().resolve()
    except OSError:
        resolved = path.expanduser()

    mei_parts = [part for part in resolved.parts if _MEIPASS_DIR.fullmatch(part)]
    if not mei_parts:
        return False

    # A CA bundle under this process's own one-file extraction is safe while
    # this process runs. Any other _MEI directory belongs to another process
    # (commonly FiercySetup.exe) and may disappear independently.
    if active_root is not None:
        try:
            resolved.relative_to(active_root.resolve())
            return False
        except (OSError, ValueError):
            return True

    # Source/onedir builds have no active _MEIPASS; never inherit a one-file
    # parent's temporary CA path into them.
    return True


def resolve_ca_bundle(*, certifi_path: str | Path | None = None,
                      meipass: str | Path | None = None,
                      executable: str | Path | None = None) -> Path:
    candidates: list[Path] = []
    if certifi_path is not None:
        candidates.append(Path(certifi_path))
    else:
        try:
            import certifi
            candidates.append(Path(certifi.where()))
        except Exception:
            pass

    bundle_roots: list[Path] = []
    active_root = _active_meipass_root(meipass)
    if active_root is not None:
        bundle_roots.append(active_root)
    if executable is not None:
        executable_parent = Path(executable).resolve().parent
    else:
        executable_parent = Path(sys.executable).resolve().parent
    bundle_roots.extend((executable_parent / "_internal", executable_parent))

    for root in bundle_roots:
        candidates.extend((root / "certifi" / "cacert.pem", root / "_internal" / "certifi" / "cacert.pem"))

    checked: set[str] = set()
    for candidate in candidates:
        try:
            key = str(candidate.resolve())
        except OSError:
            key = str(candidate)
        if key in checked:
            continue
        checked.add(key)
        if _is_valid_bundle(candidate):
            return candidate.resolve()

    locations = "\n".join(f" - {item}" for item in candidates) or " - (пути не определены)"
    raise FileNotFoundError(
        "В комплекте FiercyLauncher не найден корректный набор HTTPS-сертификатов "
        "certifi/cacert.pem. Переустанови лаунчер из полного официального архива. "
        "Проверка TLS не отключалась. Проверенные пути:\n" + locations
    )


def configure_tls_bundle(*, certifi_path: str | Path | None = None,
                          meipass: str | Path | None = None,
                          executable: str | Path | None = None) -> Path:
    """Point HTTPS clients at this process's CA bundle.

    Valid custom CA bundles are respected, except for volatile PyInstaller
    extraction paths inherited from a different process.
    """
    bundle = resolve_ca_bundle(certifi_path=certifi_path, meipass=meipass, executable=executable)
    active_root = _active_meipass_root(meipass)
    for variable in ("REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "SSL_CERT_FILE"):
        current = os.environ.get(variable, "").strip().strip('"')
        if current:
            existing = Path(current).expanduser()
            if _is_valid_bundle(existing) and not _is_stale_meipass_bundle(existing, active_root):
                continue
        os.environ[variable] = str(bundle)

    # requests normally reads REQUESTS_CA_BUNDLE from the environment. Also
    # repair its cached default for callers that disable trust_env or use the
    # adapter's default CA path explicitly.
    adapters = sys.modules.get("requests.adapters")
    if adapters is not None:
        setattr(adapters, "DEFAULT_CA_BUNDLE", str(bundle))
    return bundle
