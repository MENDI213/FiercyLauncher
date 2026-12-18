"""Публичный каталог Feed The Beast и установщик FTB-модпаков.

FTB разрешает сторонним лаунчерам использовать API при условии собственного User-Agent.
См. https://website.staging.ftb.dev/blog/p/ftb-api
"""
from __future__ import annotations

import concurrent.futures
import html
import json
import logging
import re
import tempfile
import threading
import time
import zipfile
from pathlib import Path
from urllib.parse import urlsplit

import requests
from PyQt5.QtCore import QThread, pyqtSignal

from config.version import USER_AGENT
from core.repository.registry import strip_prefix
from services.update_download import DownloadCancelled

log = logging.getLogger("fiercy.ftb")
API = "https://api.feed-the-beast.com/v1/modpacks/public/modpack"
MAX_SEARCH = 100


class FTBError(RuntimeError):
    pass


def _plain(value, limit=500):
    text = html.unescape(re.sub(r"<[^>]{1,2000}>", " ", str(value or "")))
    return re.sub(r"\s+", " ", text).strip()[:limit]


def _safe_https_image(value):
    raw = str(value or "").strip()
    parsed = urlsplit(raw)
    if parsed.scheme == "https" and parsed.hostname and not parsed.username and not parsed.password:
        return raw[:1500]
    return ""


def _pack_image(pack: dict) -> str:
    for key in ("icon", "iconUrl", "logo", "image", "imageUrl", "art", "artwork", "thumbnail"):
        value = pack.get(key)
        if isinstance(value, dict):
            value = value.get("url") or value.get("src") or value.get("thumbnail")
        url = _safe_https_image(value)
        if url:
            return url
    images = pack.get("images")
    if isinstance(images, list):
        for item in images:
            if isinstance(item, dict):
                url = _safe_https_image(item.get("url") or item.get("src"))
                if url:
                    return url
    return ""


def _safe_int(value, default=0) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError, OverflowError):
        return int(default)


def normalize_pack(pack: dict) -> dict:
    pack_id = _safe_int(pack.get("id", 0))
    if pack_id <= 0:
        raise FTBError("FTB вернул сборку без корректного ID.")
    name = _plain(pack.get("name") or pack.get("title") or f"FTB pack {pack_id}", 120)
    description = _plain(pack.get("description") or pack.get("synopsis") or pack.get("summary") or "Сборка Feed The Beast.")
    pack_type = _plain(pack.get("type", "Modpack"), 60)
    versions = pack.get("versions") if isinstance(pack.get("versions"), list) else []
    latest = ""
    if versions:
        try:
            latest = str(max(versions, key=lambda item: int(item.get("id", 0) or 0)).get("name", ""))
        except (TypeError, ValueError, AttributeError):
            latest = ""
    return {
        "project_id": f"ftb-{pack_id}", "slug": str(pack_id), "title": name,
        "description": description, "downloads": max(0, _safe_int(pack.get("downloads", pack.get("installs", 0)))),
        "follows": 0, "author": "Feed The Beast", "icon_url": _pack_image(pack),
        "categories": [pack_type] + ([f"Версия {latest}"] if latest else []),
        "project_type": "modpack", "source": "ftb", "date_modified": str(pack.get("updated", "") or ""),
        "website": _safe_https_image((pack.get("links") or {}).get("website", "")) if isinstance(pack.get("links"), dict) else "",
        "distribution_allowed": True,
    }


class FTBClient:
    """Тонкий клиент официального публичного API без секретных ключей."""
    def __init__(self, session=None):
        self.http = session if session is not None else requests

    def get(self, path: str, params=None) -> dict:
        url = API + path
        try:
            response = self.http.get(
                url, params=params,
                headers={"Accept": "application/json", "User-Agent": USER_AGENT},
                timeout=(8, 25), allow_redirects=False,
            )
        except requests.RequestException as exc:
            raise FTBError(f"FTB API недоступен: {exc.__class__.__name__}") from None
        if response.status_code != 200:
            raise FTBError(f"FTB API вернул HTTP {response.status_code}.")
        try:
            payload = response.json()
        except ValueError:
            raise FTBError("FTB API вернул некорректный JSON.") from None
        if isinstance(payload, dict) and isinstance(payload.get("data"), dict):
            payload = payload["data"]
        if not isinstance(payload, dict):
            raise FTBError("FTB API вернул неожиданный формат ответа.")
        return payload

    def search_ids(self, query: str, limit: int = 24) -> tuple[list[int], int]:
        limit = max(1, min(MAX_SEARCH, int(limit)))
        term = str(query or "").strip()
        if term:
            if len(term) < 4:
                raise FTBError("Для поиска в каталоге FTB введи минимум 4 символа.")
            data = self.get(f"/search/{limit}", {"term": term[:100]})
        else:
            data = self.get(f"/popular/installs/{limit}")
        packs = data.get("packs", [])
        if not isinstance(packs, list):
            raise FTBError("FTB API не вернул список сборок.")
        ids = []
        for item in packs:
            raw = item.get("id") if isinstance(item, dict) else item
            try:
                value = int(raw)
            except (TypeError, ValueError):
                continue
            if value > 0 and value not in ids:
                ids.append(value)
        try:
            total = int(data.get("total", len(ids)) or len(ids))
        except (TypeError, ValueError):
            total = len(ids)
        return ids, max(len(ids), total)

    def pack(self, pack_id: int) -> dict:
        if int(pack_id) <= 0:
            raise FTBError("Некорректный ID сборки FTB.")
        return self.get(f"/{int(pack_id)}")

    def version(self, pack_id: int, version_id: int) -> dict:
        if int(pack_id) <= 0 or int(version_id) <= 0:
            raise FTBError("Некорректный ID версии FTB.")
        return self.get(f"/{int(pack_id)}/{int(version_id)}")


def parse_targets(targets: list) -> dict:
    result = {"minecraft_version": "", "loader": "vanilla", "loader_version": "", "java_version": ""}
    for target in targets or []:
        if not isinstance(target, dict):
            continue
        kind = str(target.get("type", "")).lower()
        name = str(target.get("name", "")).strip().lower().replace(" ", "")
        version = str(target.get("version") or "").strip()
        if kind == "game" and name in {"minecraft", "minecraftjava"}:
            result["minecraft_version"] = version
        elif kind == "modloader":
            loader = name.replace("neo-forge", "neoforge").replace("neoforged", "neoforge")
            if loader in {"neoforge", "forge", "fabric", "quilt"}:
                result["loader"], result["loader_version"] = loader, version
        elif kind == "runtime" and name == "java":
            result["java_version"] = version
    return result


def _normalise_version(version: dict) -> dict:
    targets = parse_targets(version.get("targets", []))
    version_id = _safe_int(version.get("id", 0))
    if version_id <= 0:
        return {}
    name = _plain(version.get("name") or f"Версия {version_id}", 120)
    return {
        "id": str(version_id), "name": name, "version_number": name,
        "game_versions": [targets["minecraft_version"]] if targets["minecraft_version"] else [],
        "loaders": [targets["loader"]] if targets["loader"] != "vanilla" else [],
        "version_type": "release" if str(version.get("type", "")).lower() in {"release", "stable"} else "beta",
        "date_published": str(version.get("updated", "") or ""),
    }


class FTBSearchWorker(QThread):
    loaded = pyqtSignal(dict)
    failed = pyqtSignal(str)

    def __init__(self, query="", game_version="", loader="", project_type="modpack", sort="downloads",
                 offset=0, limit=24, parent=None, **_ignored):
        super().__init__(parent)
        self.query = str(query or "").strip()
        self.project_type = str(project_type or "modpack")
        self.offset = max(0, int(offset))
        self.limit = max(1, min(24, int(limit)))

    def run(self):
        try:
            if self.project_type != "modpack":
                raise FTBError("FTB предоставляет готовые сборки. Выбери тип «Готовые сборки».")
            client = FTBClient()
            ids, total = client.search_ids(self.query, min(MAX_SEARCH, self.offset + self.limit))
            if self.offset >= len(ids):
                self.loaded.emit({"results": [], "total_hits": len(ids), "offset": self.offset, "limit": self.limit})
                return
            selected = ids[self.offset:self.offset + self.limit]
            results = []
            def load_one(pack_id):
                try:
                    return normalize_pack(client.pack(pack_id))
                except Exception as exc:
                    log.warning("Не удалось загрузить FTB pack %s: %s", pack_id, exc)
                    return None
            with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
                for item in pool.map(load_one, selected):
                    if item:
                        results.append(item)
            self.loaded.emit({"results": results, "total_hits": min(total, MAX_SEARCH),
                              "offset": self.offset, "limit": self.limit})
        except Exception as exc:
            self.failed.emit(f"FTB: {exc}")


class FTBDetailsWorker(QThread):
    loaded = pyqtSignal(dict)
    failed = pyqtSignal(str)

    def __init__(self, project_id: str, game_version="", loader="", project_type="modpack", parent=None, **_ignored):
        super().__init__(parent)
        self.project_id = str(project_id)

    def run(self):
        try:
            raw = strip_prefix(self.project_id)
            if not raw.isdigit():
                raise FTBError("Некорректный ID сборки FTB.")
            data = FTBClient().pack(int(raw))
            project = normalize_pack(data)
            project["id"] = project["project_id"]
            project["body"] = _plain(data.get("description") or data.get("synopsis") or data.get("summary") or "Описание не добавлено.", 20000)
            project["gallery"] = []
            versions_raw = data.get("versions", [])
            versions = [_normalise_version(v) for v in versions_raw if isinstance(v, dict)] if isinstance(versions_raw, list) else []
            versions = [v for v in versions if v]
            versions.sort(key=lambda item: int(item["id"]), reverse=True)
            if not versions:
                raise FTBError("У этой сборки FTB пока нет доступных клиентских версий.")
            self.loaded.emit({"project": project, "versions": versions})
        except Exception as exc:
            self.failed.emit(f"Не удалось открыть сборку FTB: {exc}")


class FTBInstallWorker(QThread):
    """Создаёт маленький подписанный по структуре marker-архив; реальные файлы ставит importer."""
    completed = pyqtSignal(list)
    failed = pyqtSignal(str)
    progress = pyqtSignal(str)
    warnings = pyqtSignal(list)
    cancelled = pyqtSignal()

    def __init__(self, project_id, game_version, loader, instance_dir, project_type="modpack", version_id="",
                 parent=None, download_control=None, rate_limiter=None):
        super().__init__(parent)
        self.project_id = str(project_id)
        self.version_id = str(version_id or "")
        self.instance_dir = Path(instance_dir)
        self.download_control = download_control
        self.cancel_event = download_control.cancel_event if download_control is not None else threading.Event()

    def cancel(self):
        if self.download_control is not None:
            self.download_control.cancel()
        else:
            self.cancel_event.set()

    def pause(self):
        if self.download_control is not None:
            self.download_control.pause()

    def resume(self):
        if self.download_control is not None:
            self.download_control.resume()

    def _check_cancelled(self):
        if self.download_control is not None:
            self.download_control.checkpoint(0)
        elif self.cancel_event.is_set():
            raise DownloadCancelled("Установка сборки FTB отменена.")

    def run(self):
        temp_path = None
        try:
            self._check_cancelled()
            raw_id = strip_prefix(self.project_id)
            if not raw_id.isdigit():
                raise FTBError("Некорректный ID сборки FTB.")
            pack_id = int(raw_id)
            client = FTBClient()
            self.progress.emit("Получаем список версий Feed The Beast…")
            pack = client.pack(pack_id)
            versions = pack.get("versions", []) if isinstance(pack.get("versions"), list) else []
            selected_id = int(self.version_id) if self.version_id.isdigit() else 0
            if selected_id <= 0:
                candidates = [v for v in versions if isinstance(v, dict) and int(v.get("id", 0) or 0) > 0]
                if not candidates:
                    raise FTBError("У сборки нет доступных версий.")
                candidates.sort(key=lambda item: int(item.get("id", 0)), reverse=True)
                selected_id = int(candidates[0]["id"])
            self._check_cancelled()
            self.progress.emit("Получаем манифест выбранной версии FTB…")
            payload = client.version(pack_id, selected_id)
            targets = parse_targets(payload.get("targets", []))
            if not targets["minecraft_version"]:
                raise FTBError("В манифесте FTB не указана версия Minecraft.")
            if targets["loader"] not in {"vanilla", "forge", "neoforge", "fabric", "quilt"}:
                raise FTBError(f"Неизвестный загрузчик FTB: {targets['loader']}.")
            metadata = {
                "schema": 1, "format": "ftb", "pack_id": pack_id, "version_id": selected_id,
                "name": _plain(pack.get("name") or payload.get("name") or f"FTB pack {pack_id}", 120),
                "minecraft_version": targets["minecraft_version"], "loader": targets["loader"],
                "loader_version": targets["loader_version"], "java_version": targets["java_version"],
                "payload": payload,
            }
            self._check_cancelled()
            self.instance_dir.mkdir(parents=True, exist_ok=True)
            fd, temp_name = tempfile.mkstemp(prefix=f"ftb-{pack_id}-{selected_id}-", suffix=".zip", dir=str(self.instance_dir))
            import os
            os.close(fd)
            temp_path = Path(temp_name)
            with zipfile.ZipFile(temp_path, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as archive:
                archive.writestr("ftb.json", json.dumps(metadata, ensure_ascii=False, separators=(",", ":")))
            self.progress.emit("Манифест FTB готов. Передаём сборку установщику…")
            optional_count = sum(1 for item in payload.get("files", [])
                                 if isinstance(item, dict) and bool(item.get("optional", False)))
            warnings = ([f"В сборке есть {optional_count} необязательных файла. Они пропущены при автоматической установке."]
                        if optional_count else [])
            self.warnings.emit(warnings)
            self.completed.emit([str(temp_path)])
            temp_path = None
        except DownloadCancelled:
            self.cancelled.emit()
        except Exception as exc:
            log.exception("FTB installation manifest failed")
            self.failed.emit(f"FTB: {exc}")
        finally:
            if temp_path is not None:
                try:
                    temp_path.unlink(missing_ok=True)
                except OSError:
                    pass
