"""Create source and portable Windows release archives plus SHA256SUMS.txt."""
from __future__ import annotations

import hashlib
import os
import zipfile
from pathlib import Path

from release_packaging import should_exclude_pem

ROOT = Path(__file__).resolve().parent
EXCLUDE_DIRS = {
    ".git", ".venv", "__pycache__", "build", "dist", "release_assets",
    ".pytest_cache", ".mypy_cache", ".ruff_cache", "admin_panel", "control", "node_modules",
    "logs", "instances", "runtime", "saves", "modpack-downloads", "updates",
    ".fiercy", ".minecraft", "profiles", "temp", "tmp", "crash-reports",
    "screenshots", "resourcepacks", "shaderpacks", "mods", ".idea", ".vscode",
}
EXCLUDE_FILES = {
    ".env", ".env.local", "desktop.ini", "profiles.json", "credentials.json",
    "launcher_profiles.json", "accounts.json", "auth.json", "tokens.json",
    "server.local.json", "secrets.local.json",
}


def add_tree(archive: zipfile.ZipFile, folder: Path, arc_prefix: str,
             include_hidden: bool = True) -> None:
    folder = Path(folder)
    for current, dirs, files in os.walk(folder):
        current_path = Path(current)
        dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS and (include_hidden or not d.startswith("."))
                   and not (d == "config" and current_path != folder)]
        for filename in files:
            lowered = filename.lower()
            if (filename in EXCLUDE_FILES or filename.endswith((".pyc", ".pyo", ".log", ".download", ".bak"))
                    or lowered.endswith(("-installer.jar.log", ".key", ".sqlite", ".sqlite3", ".db"))
                    or any(token in lowered for token in ("token", "credential", "secret", "account"))
                    and filename not in {"api_keys.py"}):
                continue
            if filename.startswith(".") and not include_hidden:
                continue
            full = current_path / filename
            if full.is_symlink() or not full.is_file():
                continue
            rel = full.relative_to(folder)
            # Keep exactly the public root-CA list needed by requests/certifi.
            # Arbitrary PEM files (including private keys) remain excluded.
            if should_exclude_pem(rel, full):
                continue
            archive.write(full, (Path(arc_prefix) / rel).as_posix())


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()



def write_integrity_manifest(package_root: Path, relative_files: list[str], manifest_path: Path) -> Path:
    """Write release-time SHA-256 values; never generate a baseline at runtime."""
    package_root = Path(package_root).resolve()
    files = {}
    for relative in relative_files:
        candidate = (package_root / relative).resolve()
        if package_root not in candidate.parents or not candidate.is_file():
            continue
        files[Path(relative).as_posix()] = sha256(candidate)
    if not files:
        raise RuntimeError(f"Не удалось сформировать контрольный манифест для {package_root}")
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(
        __import__("json").dumps({"schema": 1, "algorithm": "sha256", "files": files},
                                  ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return manifest_path


def _source_integrity_files(root: Path) -> list[str]:
    candidates = [p.relative_to(root).as_posix() for p in root.glob("*.py") if p.is_file()]
    for package in ("core", "services", "utils", "config", "ui", "widgets", "animations", "styles"):
        folder = root / package
        if folder.is_dir():
            candidates.extend(p.relative_to(root).as_posix() for p in folder.rglob("*")
                              if p.is_file() and (p.suffix in {".py", ".json"} or p.name == "release_public_key.txt")
                              and "__pycache__" not in p.parts and ".local." not in p.name)
    for folder in (root / "assets" / "themes", root / "content"):
        if folder.is_dir():
            candidates.extend(p.relative_to(root).as_posix() for p in folder.rglob("*")
                              if p.is_file() and p.name != "integrity.json")
    return sorted(set(candidates))

def build_release_archives(root: Path = ROOT) -> list[Path]:
    root = Path(root).resolve()
    out = root / "release_assets"
    out.mkdir(exist_ok=True)
    created: list[Path] = []

    source_integrity = root / "content" / "integrity.json"
    write_integrity_manifest(root, _source_integrity_files(root), source_integrity)

    source_zip = out / "FiercyLauncher-source.zip"
    with zipfile.ZipFile(source_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=8) as archive:
        add_tree(archive, root, "FiercyLauncher")
    created.append(source_zip)
    print(f"Created {source_zip}")

    portable = root / "dist" / "FiercyLauncher"
    portable_zip = out / "FiercyLauncher-win64.zip"
    if (portable / "FiercyLauncher.exe").is_file():
        internal = portable / "_internal"
        portable_files = ["FiercyLauncher.exe"]
        if internal.is_dir():
            for folder in (internal / "assets" / "themes", internal / "content"):
                if folder.is_dir():
                    portable_files.extend(p.relative_to(portable).as_posix() for p in folder.rglob("*")
                                          if p.is_file() and p.name != "integrity.json")
        write_integrity_manifest(portable, sorted(set(portable_files)),
                                 internal / "content" / "integrity.json")
        with zipfile.ZipFile(portable_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            add_tree(archive, portable, "FiercyLauncher", include_hidden=True)
        ca_member = "FiercyLauncher/_internal/certifi/cacert.pem"
        with zipfile.ZipFile(portable_zip) as archive:
            if ca_member not in archive.namelist():
                raise RuntimeError(
                    "Portable ZIP создан без certifi/cacert.pem. Публикация остановлена: "
                    "игроки не смогут использовать HTTPS. Проверь PyInstaller и фильтр PEM."
                )
        created.append(portable_zip)
        print(f"Created {portable_zip}")
    else:
        print("Windows package skipped (run build_windows.bat first).")

    assets = sorted([path for path in out.glob("*.zip")] + ([out / "FiercySetup.exe"] if (out / "FiercySetup.exe").is_file() else []))
    sums = out / "SHA256SUMS.txt"
    sums.write_text("".join(f"{sha256(path)}  {path.name}\n" for path in assets), encoding="utf-8")
    created.append(sums)
    print(f"Created {sums}")
    return created


if __name__ == "__main__":
    build_release_archives()
