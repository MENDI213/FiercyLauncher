#!/usr/bin/env python3
"""Build the SHA-256 manifest consumed by FiercyLauncher.

Scans all nested pack files under the supported directories, plus the root
Minecraft options.txt file. Minecraft runtime, Java, libraries, saves and logs
are deliberately excluded.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOTS = (
    "mods", "config", "defaultconfigs", "kubejs", "tacz",
    "resourcepacks", "shaderpacks", "datapacks",
)
ROOT_FILES = ("options.txt",)
MAX_RAW_FILE_SIZE = 90 * 1024 * 1024
MAX_RELEASE_ASSET_SIZE = 2_000_000_000 - 1
MAX_ORDINARY_GIT_FILE_SIZE = 100 * 1024 * 1024
MAX_RELEASE_ASSETS = 1000
IGNORE_NAMES = {".gitkeep", ".ds_store", "thumbs.db"}
RELEASE_TAG = "fiercyzombi-assets"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_pack_config(path: Path) -> dict:
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise SystemExit(f"Не удалось прочитать {path.name}: {exc}") from exc

    required = ("id", "name", "version", "minecraft_version", "loader", "loader_version")
    missing = [key for key in required if not str(payload.get(key, "")).strip()]
    if missing:
        raise SystemExit("В fiercy-pack.json не заполнены поля: " + ", ".join(missing))
    if payload["id"] != "fiercyzombi":
        raise SystemExit("id в fiercy-pack.json должен быть fiercyzombi")
    if payload["minecraft_version"] != "1.21.1" or payload["loader"] != "neoforge":
        raise SystemExit("Текущая версия FiercyLauncher ожидает Minecraft 1.21.1 + NeoForge")
    if not str(payload["loader_version"]).startswith("21.1."):
        raise SystemExit("Для Minecraft 1.21.1 укажи NeoForge версии 21.1.x")
    return payload


def is_git_lfs_tracked(root: Path, relative_path: str) -> bool:
    try:
        result = subprocess.run(
            ["git", "check-attr", "filter", "--", relative_path],
            cwd=root, capture_output=True, text=True, timeout=10, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0 and result.stdout.strip().endswith(": filter: lfs")


def is_lfs_pointer(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            header = handle.read(128)
        return header.startswith(b"version https://git-lfs.github.com/spec/v1\n")
    except OSError:
        return False


def collect_files(root: Path) -> tuple[list[dict], list[Path]]:
    entries: list[dict] = []
    release_dir = root / "dist" / "fiercy-release-assets"
    if release_dir.exists():
        shutil.rmtree(release_dir)
    release_dir.mkdir(parents=True, exist_ok=True)

    too_large: list[str] = []
    skipped_packwiz: list[str] = []
    release_assets: dict[str, Path] = {}
    candidates: list[Path] = []

    for folder in ROOTS:
        directory = root / folder
        if directory.is_dir():
            candidates.extend(path for path in directory.rglob("*") if path.is_file())

    # options.txt lives in the Minecraft instance root, not in config/.
    for filename in ROOT_FILES:
        path = root / filename
        if path.is_file():
            candidates.append(path)

    seen_paths: set[str] = set()
    for path in sorted(candidates, key=lambda item: item.relative_to(root).as_posix().casefold()):
        if path.is_symlink() or not path.is_file():
            continue
        relative = path.relative_to(root).as_posix()
        if relative.casefold() in seen_paths:
            continue
        seen_paths.add(relative.casefold())

        name = path.name.casefold()
        if name in IGNORE_NAMES or name.endswith((".part", ".tmp", ".disabled")):
            continue
        if name.endswith(".pw.toml"):
            skipped_packwiz.append(relative)
            continue
        if relative.startswith("mods/") and path.suffix.casefold() != ".jar":
            continue

        size = path.stat().st_size
        if is_lfs_pointer(path):
            raise SystemExit(
                f"{relative} выглядит как Git LFS pointer, а не как реальный файл. "
                "Проверь checkout lfs: true в GitHub Actions."
            )
        lfs_tracked = is_git_lfs_tracked(root, relative)
        if size > MAX_ORDINARY_GIT_FILE_SIZE and not lfs_tracked:
            raise SystemExit(
                f"{relative} имеет размер {size / 1024 / 1024:.1f} MiB и не отслеживается Git LFS. "
                "GitHub блокирует обычные Git-файлы больше 100 MiB. Настрой git lfs track для этого файла."
            )
        if size > MAX_RELEASE_ASSET_SIZE:
            too_large.append(f"{relative} ({size / 1024 / 1024:.1f} MiB)")
            continue

        digest = sha256_file(path)
        item = {"path": relative, "size": size, "sha256": digest}
        if lfs_tracked or size > MAX_RAW_FILE_SIZE:
            asset_name = f"{digest}.bin"
            asset_path = release_dir / asset_name
            if asset_name not in release_assets:
                shutil.copy2(path, asset_path)
                release_assets[asset_name] = asset_path
            item.update({"delivery": "release_asset", "asset_name": asset_name})
        else:
            item["delivery"] = "raw"
        entries.append(item)

    if too_large:
        raise SystemExit(
            "Эти файлы превышают лимит 2 GiB одного GitHub Release asset:\n  "
            + "\n  ".join(too_large)
        )
    if skipped_packwiz:
        print("Пропущены метаданные Packwiz (не являются игровыми файлами):", file=sys.stderr)
        for relative in skipped_packwiz:
            print("  " + relative, file=sys.stderr)
        if not any(item["path"].startswith("mods/") for item in entries):
            raise SystemExit(
                "В mods/ найдены только *.pw.toml, но не JAR-файлы. "
                "Текущий FiercyLauncher ожидает готовые .jar в mods/."
            )
    if not entries:
        raise SystemExit(
            "В управляемых папках и среди корневых options-файлов нет игрового содержимого. "
            "Пустой манифест публиковать нельзя."
        )

    entries.sort(key=lambda item: item["path"].casefold())
    assets = sorted(release_assets.values())
    if len(assets) > MAX_RELEASE_ASSETS:
        raise SystemExit(
            f"В GitHub Release найдено {len(assets)} больших файлов; лимит workflow — {MAX_RELEASE_ASSETS}. "
            "Объедини большие файлы в несколько разумных архивов."
        )
    if not assets:
        try:
            release_dir.rmdir()
            release_dir.parent.rmdir()
        except OSError:
            pass
    return entries, assets


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--revision", default=os.environ.get("GITHUB_SHA", ""))
    args = parser.parse_args()

    root = Path(__file__).resolve().parents[1]
    revision = str(args.revision).strip().lower()
    if len(revision) != 40 or any(char not in "0123456789abcdef" for char in revision):
        raise SystemExit("Не удалось определить полный GITHUB_SHA текущего commit")

    pack = load_pack_config(root / "fiercy-pack.json")
    files, release_assets = collect_files(root)
    manifest = {
        "schema_version": 1,
        "pack": pack,
        "source": {
            "owner": "MENDI213",
            "repo": "FiercyZombi",
            "branch": "main",
            "revision": revision,
            "release_tag": RELEASE_TAG,
        },
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "files": files,
    }

    target = root / "fiercy-manifest.json"
    temporary = target.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(target)
    total_mib = sum(item["size"] for item in files) / 1024 / 1024
    print(f"Manifest generated: {len(files)} files, {total_mib:.1f} MiB")
    print(f"Release assets: {len(release_assets)}")
    print(f"Version: {pack['version']} · Minecraft {pack['minecraft_version']} · {pack['loader']} {pack['loader_version']}")
    print("Root files included:", ", ".join(ROOT_FILES))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
