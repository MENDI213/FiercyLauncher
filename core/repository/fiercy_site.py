"""Источник «Fiercy»: каталог собственного сайта (FastAPI, /api/v1/...).

Файлы скачиваются только с хоста API, размер ограничен, SHA-256 из манифеста обязателен,
пути в манифесте проходят проверку на выход за пределы папки сборки.
"""
from __future__ import annotations

import hashlib
import logging
import re
import threading
from pathlib import Path, PurePosixPath
from urllib.parse import quote, urljoin, urlsplit

import requests
from PyQt5.QtCore import QThread, pyqtSignal

from config import api_keys as secrets
from config.version import USER_AGENT
from core.repository.registry import strip_prefix
from services.update_download import DownloadCancelled

log = logging.getLogger("fiercy.site")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,80}$")
ALLOWED_DIRS = {"mod": ("mods",), "resourcepack": ("resourcepacks",), "shader": ("shaderpacks",)}
MAX_FILE = 512 * 1024 * 1024


class SiteError(RuntimeError):
    pass


def normalize_item(item: dict) -> dict:
    kind = str(item.get("type", "mod"))
    if kind not in {"mod", "modpack", "resourcepack", "shader"}:
        kind = "mod"
    return {"project_id": f"fy-{item.get('slug', '')}", "slug": str(item.get("slug", "")),
            "title": str(item.get("title", ""))[:120], "description": str(item.get("description", ""))[:500],
            "downloads": int(item.get("downloads", 0) or 0), "follows": 0, "author": "Fiercy",
            "icon_url": "", "categories": [str(x) for x in [item.get("loader"), item.get("minecraft_version")] if x],
            "project_type": kind, "source": "fiercy", "date_modified": str(item.get("updated_at", "") or "")}


class SiteClient:
    def __init__(self, base: str | None = None, session=None):
        self.base = (secrets.fiercy_api_base() if base is None else base).rstrip("/")
        if not self.base.startswith("https://"):
            raise SiteError("Сайт Fiercy не подключён: укажи https-адрес API в config/secrets.local.json (fiercy_api_base).")
        self.host = (urlsplit(self.base).hostname or "").lower()
        self.http = session or requests

    def get(self, path: str, params=None) -> dict:
        try:
            r = self.http.get(self.base + path, params=params, headers={"User-Agent": USER_AGENT}, timeout=(8, 25),
                              allow_redirects=False)
        except requests.RequestException as exc:
            raise SiteError(f"Сайт Fiercy недоступен: {exc.__class__.__name__}") from None
        if r.status_code != 200:
            raise SiteError(f"Сайт Fiercy вернул {r.status_code}.")
        try:
            data = r.json()
        except ValueError:
            raise SiteError("Некорректный ответ сайта.") from None
        if not isinstance(data, dict):
            raise SiteError("Неожиданный формат ответа.")
        return data

    def catalog(self, query: str, kind: str, offset: int, limit: int) -> dict:
        params = {"type": kind, "limit": max(1, min(100, limit)), "offset": max(0, offset)}
        if query:
            params["q"] = query[:100]
        data = self.get("/api/v1/catalog", params)
        items = [normalize_item(i) for i in data.get("items", []) if isinstance(i, dict) and SLUG_RE.match(str(i.get("slug", "")))]
        return {"results": items, "total_hits": int(data.get("total", len(items)) or 0), "offset": offset, "limit": limit}

    def manifest(self, slug: str, version: str = "") -> dict:
        if not SLUG_RE.match(slug):
            raise SiteError("Некорректный идентификатор.")
        return self.get(f"/api/v1/packs/{quote(slug)}/manifest", {"version": version} if version else None)

    def file_url(self, raw: str) -> str:
        url = urljoin(self.base + "/", str(raw))
        parts = urlsplit(url)
        if parts.scheme != "https" or (parts.hostname or "").lower() != self.host:
            raise SiteError("Файл манифеста указывает на чужой домен — загрузка отклонена.")
        return url


def safe_relative(path: str, allowed_dirs: tuple[str, ...]) -> PurePosixPath:
    rel = PurePosixPath(str(path).replace("\\", "/"))
    if rel.is_absolute() or ".." in rel.parts or not rel.parts or rel.parts[0] not in allowed_dirs or len(str(rel)) > 200:
        raise SiteError(f"Недопустимый путь в манифесте: {str(path)[:80]}")
    return rel


class SiteSearchWorker(QThread):
    loaded = pyqtSignal(dict)
    failed = pyqtSignal(str)

    def __init__(self, query="", project_type="mod", offset=0, limit=24, parent=None, **_ignored):
        super().__init__(parent)
        self.args = (query.strip(), project_type, int(offset), int(limit))

    def run(self):
        try:
            self.loaded.emit(SiteClient().catalog(*self.args))
        except Exception as exc:
            self.failed.emit(f"Fiercy: {exc}")


class SiteDetailsWorker(QThread):
    loaded = pyqtSignal(dict)
    failed = pyqtSignal(str)

    def __init__(self, project_id: str, project_type="mod", parent=None, **_ignored):
        super().__init__(parent)
        self.slug = strip_prefix(project_id)

    def run(self):
        try:
            client = SiteClient()
            if not SLUG_RE.match(self.slug):
                raise SiteError("Некорректный идентификатор.")
            data = client.get(f"/api/v1/catalog/{quote(self.slug)}")
            project = normalize_item(data)
            project["id"] = project["project_id"]
            project["body"] = str(data.get("description", ""))[:20000] or "Описание не добавлено."
            project["gallery"] = []
            versions = [{"id": str(v.get("version", "")), "version_number": str(v.get("version", "")), "name": str(v.get("version", "")),
                         "game_versions": [str(data.get("minecraft_version", ""))], "loaders": [str(data.get("loader", ""))],
                         "version_type": "release"} for v in data.get("versions", []) if isinstance(v, dict)]
            self.loaded.emit({"project": project, "versions": versions})
        except Exception as exc:
            self.failed.emit(f"Не удалось открыть проект Fiercy: {exc}")


class SiteInstallWorker(QThread):
    completed = pyqtSignal(list)
    failed = pyqtSignal(str)
    progress = pyqtSignal(str)
    warnings = pyqtSignal(list)
    cancelled = pyqtSignal()

    def __init__(self, project_id, game_version, loader, instance_dir, project_type="mod", version_id="",
                 parent=None, download_control=None, rate_limiter=None):
        super().__init__(parent)
        self.slug, self.project_type = strip_prefix(project_id), project_type
        self.instance_dir, self.version_id = Path(instance_dir), str(version_id or "")
        self.download_control, self.rate_limiter = download_control, rate_limiter
        self.cancel_event = download_control.cancel_event if download_control is not None else threading.Event()

    def cancel(self):
        (self.download_control.cancel() if self.download_control is not None else self.cancel_event.set())

    def pause(self):
        if self.download_control is not None:
            self.download_control.pause()

    def resume(self):
        if self.download_control is not None:
            self.download_control.resume()

    def run(self):
        saved: list[Path] = []
        try:
            if self.project_type == "modpack":
                raise SiteError("Сборки с сайта Fiercy устанавливаются через раздел FiercyCity (скоро).")
            client = SiteClient()
            manifest = client.manifest(self.slug, self.version_id)
            allowed = ALLOWED_DIRS.get(self.project_type, ("mods",))
            root = self.instance_dir.resolve()
            for entry in manifest.get("files", []):
                if self.cancel_event.is_set():
                    raise DownloadCancelled("Отменено.")
                rel = safe_relative(entry.get("path", ""), allowed)
                digest = str(entry.get("sha256", "")).lower()
                size = int(entry.get("size", 0) or 0)
                if not re.fullmatch(r"[0-9a-f]{64}", digest) or not 0 < size <= MAX_FILE:
                    raise SiteError(f"Манифест без корректной суммы/размера: {rel.name}")
                target = (root / rel).resolve()
                if root not in target.parents:
                    raise SiteError("Путь выходит за пределы сборки.")
                target.parent.mkdir(parents=True, exist_ok=True)
                self.progress.emit(f"Скачивание {rel.name}…")
                h, total = hashlib.sha256(), 0
                tmp = target.with_suffix(target.suffix + ".part")
                try:
                    with requests.get(client.file_url(entry.get("url", "")), stream=True, timeout=(8, 30),
                                      headers={"User-Agent": USER_AGENT}, allow_redirects=False) as r:
                        if r.status_code != 200:
                            raise SiteError(f"Сервер вернул {r.status_code} для {rel.name}.")
                        with tmp.open("wb") as fh:
                            for chunk in r.iter_content(256 * 1024):
                                if self.cancel_event.is_set():
                                    raise DownloadCancelled("Отменено.")
                                total += len(chunk)
                                if total > size:
                                    raise SiteError("Файл больше заявленного размера.")
                                h.update(chunk)
                                fh.write(chunk)
                    if total != size or h.hexdigest() != digest:
                        raise SiteError(f"Контрольная сумма {rel.name} не совпала — файл отклонён.")
                    tmp.replace(target)
                    saved.append(target)
                finally:
                    tmp.unlink(missing_ok=True)
            if not saved:
                raise SiteError("В манифесте нет файлов для установки.")
            self.completed.emit([str(p) for p in saved])
        except DownloadCancelled:
            for p in saved:
                p.unlink(missing_ok=True)
            self.cancelled.emit()
        except Exception as exc:
            for p in saved:
                p.unlink(missing_ok=True)
            self.failed.emit(str(exc))
