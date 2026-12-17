"""Клиент и воркеры CurseForge (Core API v1).

Правила, которые лаунчер соблюдает:
* игра Minecraft = gameId 432; классы: моды 6, сборки 4471, ресурспаки 12, шейдеры 6552;
* ключ хранится только в config.api_keys (env / secrets.local.json / keyring), в логи не попадает;
* автор может запретить распространение через сторонние лаунчеры (downloadUrl = null) —
  такой файл НЕ скачивается обходными путями, пользователю показывается страница проекта;
* скачивание только по https с хостов *.forgecdn.net, обязательная проверка SHA-1 из API;
* 429/5xx повторяются с экспоненциальной паузой.
"""
from __future__ import annotations

import html
import logging
import re
import threading
import time
from pathlib import Path
from urllib.parse import quote, urlsplit

import requests
from PyQt5.QtCore import QThread, pyqtSignal

from config import api_keys as secrets
from config.version import USER_AGENT
from core.mod_service import (_download_verified, _safe_filename, mods_directory)
from core.repository.registry import strip_prefix
from services.update_download import DownloadCancelled
from utils.file_utils import safe_unlink

log = logging.getLogger("fiercy.curseforge")

API = "https://api.curseforge.com/v1"
GAME_ID = 432
CLASS_IDS = {"mod": 6, "modpack": 4471, "resourcepack": 12, "shader": 6552}
LOADER_TYPES = {"forge": 1, "fabric": 4, "quilt": 5, "neoforge": 6}
SORT_FIELDS = {"relevance": 1, "follows": 2, "updated": 3, "downloads": 6, "newest": 11}
RELEASE_RANK = {1: 0, 2: 1, 3: 2}  # release > beta > alpha
CDN_SUFFIX = "forgecdn.net"


class CurseForgeError(RuntimeError):
    pass


class RestrictedFile(CurseForgeError):
    """Автор запретил скачивание сторонними приложениями."""

    def __init__(self, title: str, page: str = ""):
        super().__init__(f"Автор «{title}» запретил скачивание в сторонних лаунчерах. "
                         f"Скачай файл вручную на странице проекта{': ' + page if page else '.'}")
        self.page = page


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def html_to_markdown(source: str, limit: int = 60000) -> str:
    """Безопасно превращает HTML описания CurseForge в простой Markdown (без тегов и картинок)."""
    text = str(source or "")[:limit * 2]
    text = re.sub(r"(?is)<(script|style|iframe|object|embed|svg)\b.*?</\1\s*>", "", text)
    text = re.sub(r"(?is)<img\b[^>]*>", "", text)
    text = re.sub(r"(?is)<br\s*/?>", "\n", text)
    text = re.sub(r"(?is)</(p|div|tr|ul|ol|h[1-6])\s*>", "\n\n", text)
    text = re.sub(r"(?is)<h([1-6])[^>]*>", lambda m: "\n" + "#" * int(m.group(1)) + " ", text)
    text = re.sub(r"(?is)<li[^>]*>", "\n- ", text)
    text = re.sub(r'(?is)<a\b[^>]*href="(https://[^"]{1,500})"[^>]*>(.*?)</a>', r"[\2](\1)", text)
    text = re.sub(r"(?is)<(strong|b)\b[^>]*>(.*?)</\1\s*>", r"**\2**", text)
    text = re.sub(r"(?is)<[^>]{1,2000}>", "", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text[:limit] or "Описание не добавлено."


def normalize_project(item: dict, project_type: str) -> dict:
    authors = item.get("authors") or []
    logo = item.get("logo") or {}
    links = item.get("links") or {}
    return {
        "project_id": f"cf-{int(item.get('id', 0))}",
        "slug": str(item.get("slug", "")),
        "title": _clean(item.get("name", "Без названия"))[:120],
        "description": _clean(item.get("summary", ""))[:500],
        "downloads": int(item.get("downloadCount", 0) or 0),
        "follows": int(item.get("thumbsUpCount", 0) or 0),
        "author": _clean(authors[0].get("name", "")) if authors and isinstance(authors[0], dict) else "",
        "icon_url": str(logo.get("thumbnailUrl") or logo.get("url") or "") if isinstance(logo, dict) else "",
        "categories": [str(c.get("name", "")) for c in (item.get("categories") or []) if isinstance(c, dict)][:5],
        "project_type": project_type,
        "source": "curseforge",
        "date_modified": str(item.get("dateModified", "") or ""),
        "website": str(links.get("websiteUrl", "") or "") if isinstance(links, dict) else "",
        "distribution_allowed": item.get("allowModDistribution") is not False,
    }


def pick_files(files: list[dict], game_version: str, loader: str, project_type: str = "mod") -> list[dict]:
    """Совместимые файлы: версия игры + загрузчик (для модов), релизы выше бета/альфа, свежие выше старых."""
    result = []
    for f in files:
        if not isinstance(f, dict) or f.get("isAvailable") is False:
            continue
        versions = {str(v).lower() for v in (f.get("gameVersions") or [])}
        if game_version and game_version.lower() not in versions:
            continue
        if project_type == "mod" and loader in LOADER_TYPES and versions and not any(
                name in versions for name in (loader, loader.capitalize().lower())):
            continue
        result.append(f)
    result.sort(key=lambda f: str(f.get("fileDate", "")), reverse=True)
    result.sort(key=lambda f: RELEASE_RANK.get(int(f.get("releaseType", 1) or 1), 3))
    return result


class CurseForgeClient:
    def __init__(self, api_key: str | None = None, proxy: str | None = None, session=None):
        self.key = secrets.curseforge_api_key() if api_key is None else api_key
        self.proxy = secrets.curseforge_proxy() if proxy is None else proxy
        self.base = self.proxy or API
        self.http = session or requests
        if not (self.key or self.proxy):
            raise CurseForgeError("Не настроен ключ CurseForge. Добавь его в Настройки → Лаунчер → Источники.")

    def _headers(self) -> dict:
        headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
        if self.key and not self.proxy:
            headers["x-api-key"] = self.key
        return headers

    def get(self, path: str, params: dict | None = None, timeout=(8, 25)) -> dict:
        url = f"{self.base}{path}"
        delay = 1.0
        for attempt in range(4):
            try:
                response = self.http.get(url, params=params, headers=self._headers(), timeout=timeout,
                                         allow_redirects=False)
            except requests.RequestException as exc:
                if attempt == 3:
                    raise CurseForgeError(f"CurseForge недоступен: {exc.__class__.__name__}") from None
                time.sleep(delay)
                delay *= 2
                continue
            if response.status_code in {429, 500, 502, 503, 504} and attempt < 3:
                time.sleep(min(delay, 8))
                delay *= 2
                continue
            if response.status_code in {401, 403}:
                raise CurseForgeError("CurseForge отклонил API-ключ (401/403). Открой Настройки → Источники каталога, введи действующий ключ CurseForge и нажми «Сохранить». Modrinth от этого ключа не зависит.")
            if response.status_code == 404:
                raise CurseForgeError("Проект не найден на CurseForge.")
            if response.status_code != 200:
                raise CurseForgeError(f"CurseForge вернул ошибку {response.status_code}.")
            try:
                payload = response.json()
            except ValueError:
                raise CurseForgeError("CurseForge вернул некорректный ответ.") from None
            if not isinstance(payload, dict):
                raise CurseForgeError("CurseForge вернул неожиданный формат.")
            return payload
        raise CurseForgeError("CurseForge не ответил.")

    def search(self, query: str, project_type: str, game_version: str, loader: str, sort: str,
               offset: int, limit: int) -> dict:
        if project_type not in CLASS_IDS:
            raise CurseForgeError("Неизвестный тип контента CurseForge.")
        params = {"gameId": GAME_ID, "classId": CLASS_IDS[project_type], "pageSize": max(1, min(50, limit)),
                  "index": max(0, min(9950, offset)), "sortOrder": "desc",
                  "sortField": SORT_FIELDS.get(sort, 6)}
        if query:
            params["searchFilter"] = query[:100]
            if sort == "downloads":
                params["sortField"] = SORT_FIELDS["relevance"]
        if game_version:
            params["gameVersion"] = game_version
        if project_type == "mod" and loader in LOADER_TYPES:
            params["modLoaderType"] = LOADER_TYPES[loader]
        data = self.get("/mods/search", params)
        paging = data.get("pagination") or {}
        results = [normalize_project(i, project_type) for i in data.get("data", []) if isinstance(i, dict) and i.get("id")]
        return {"results": results, "total_hits": int(paging.get("totalCount", len(results)) or len(results)),
                "offset": offset, "limit": limit}

    def mod(self, mod_id: int) -> dict:
        data = self.get(f"/mods/{int(mod_id)}").get("data")
        if not isinstance(data, dict):
            raise CurseForgeError("CurseForge вернул пустой проект.")
        return data

    def description(self, mod_id: int) -> str:
        data = self.get(f"/mods/{int(mod_id)}/description").get("data")
        return html_to_markdown(data if isinstance(data, str) else "")

    def files(self, mod_id: int, game_version: str = "", loader: str = "", limit: int = 50) -> list[dict]:
        params = {"pageSize": limit}
        if game_version:
            params["gameVersion"] = game_version
        if loader in LOADER_TYPES:
            params["modLoaderType"] = LOADER_TYPES[loader]
        return [f for f in self.get(f"/mods/{int(mod_id)}/files", params).get("data", []) if isinstance(f, dict)]

    def file(self, mod_id: int, file_id: int) -> dict:
        data = self.get(f"/mods/{int(mod_id)}/files/{int(file_id)}").get("data")
        if not isinstance(data, dict):
            raise CurseForgeError("Файл CurseForge не найден.")
        return data

    def download_url(self, mod_id: int, file: dict, title: str = "", page: str = "") -> str:
        url = file.get("downloadUrl")
        if not url:
            try:
                url = self.get(f"/mods/{int(mod_id)}/files/{int(file['id'])}/download-url").get("data")
            except CurseForgeError:
                url = None
        if not url:
            raise RestrictedFile(title or str(mod_id), page)
        parts = urlsplit(str(url))
        host = (parts.hostname or "").lower()
        if parts.scheme != "https" or not (host == CDN_SUFFIX or host.endswith("." + CDN_SUFFIX)):
            raise CurseForgeError("CurseForge вернул ссылку на неизвестный домен — загрузка отклонена.")
        return str(url)


def file_hashes(file: dict) -> dict:
    out = {}
    for item in file.get("hashes", []) or []:
        if isinstance(item, dict) and re.fullmatch(r"[0-9a-fA-F]{32,40}", str(item.get("value", ""))):
            if item.get("algo") == 1:
                out["sha1"] = str(item["value"]).lower()
            elif item.get("algo") == 2:
                out["md5"] = str(item["value"]).lower()
    return out


# ═════════════════════════════ воркеры (сигналы совместимы с Modrinth) ═════════════════════════════
class CurseForgeSearchWorker(QThread):
    loaded = pyqtSignal(dict)
    failed = pyqtSignal(str)

    def __init__(self, query="", game_version="", loader="", project_type="mod", sort="downloads",
                 offset=0, limit=24, parent=None):
        super().__init__(parent)
        self.args = (query.strip(), project_type, game_version.strip(), loader.strip().lower(), sort,
                     max(0, int(offset)), max(1, min(50, int(limit))))

    def run(self):
        try:
            self.loaded.emit(CurseForgeClient().search(*self.args))
        except Exception as exc:
            log.warning("CurseForge поиск: %s", exc)
            self.failed.emit(f"CurseForge: {exc}")


class CurseForgeDetailsWorker(QThread):
    loaded = pyqtSignal(dict)
    failed = pyqtSignal(str)

    def __init__(self, project_id: str, game_version="", loader="", project_type="mod", parent=None):
        super().__init__(parent)
        self.project_id = strip_prefix(project_id)
        self.game_version, self.loader, self.project_type = game_version, loader.lower(), project_type

    def run(self):
        try:
            if not self.project_id.isdigit():
                raise CurseForgeError("Некорректный ID проекта CurseForge.")
            client = CurseForgeClient()
            mod_id = int(self.project_id)
            raw = client.mod(mod_id)
            project = normalize_project(raw, self.project_type)
            project["id"] = project["project_id"]
            project["body"] = client.description(mod_id)
            project["gallery"] = [{"url": s.get("url")} for s in (raw.get("screenshots") or [])
                                  if isinstance(s, dict) and str(s.get("url", "")).startswith("https://")][:12]
            files = pick_files(client.files(mod_id, self.game_version, self.loader), self.game_version,
                               self.loader, self.project_type)
            versions = []
            for f in files[:30]:
                game_versions = [v for v in f.get("gameVersions", []) if re.match(r"^\d+\.\d+", str(v))]
                loaders = [v for v in f.get("gameVersions", []) if str(v).lower() in LOADER_TYPES]
                versions.append({"id": str(f.get("id", "")), "version_number": str(f.get("displayName", f.get("fileName", ""))),
                                 "name": str(f.get("displayName", "")), "game_versions": game_versions,
                                 "loaders": [str(x).lower() for x in loaders],
                                 "version_type": {1: "release", 2: "beta", 3: "alpha"}.get(int(f.get("releaseType", 1) or 1), "release")})
            self.loaded.emit({"project": project, "versions": versions})
        except Exception as exc:
            log.warning("CurseForge описание: %s", exc)
            self.failed.emit(f"Не удалось открыть проект CurseForge: {exc}")


class CurseForgeInstallWorker(QThread):
    completed = pyqtSignal(list)
    failed = pyqtSignal(str)
    progress = pyqtSignal(str)
    warnings = pyqtSignal(list)
    cancelled = pyqtSignal()

    def __init__(self, project_id: str, game_version: str, loader: str, instance_dir: str,
                 project_type: str = "mod", version_id: str = "", parent=None,
                 download_control=None, rate_limiter=None):
        super().__init__(parent)
        self.project_id = strip_prefix(project_id)
        self.game_version, self.loader = game_version.strip(), loader.strip().lower()
        self.instance_dir = Path(instance_dir)
        self.project_type = project_type or "mod"
        self.version_id = str(version_id or "")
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

    def _check(self):
        if self.download_control is not None:
            self.download_control.checkpoint(0, self.rate_limiter)
        elif self.cancel_event.is_set():
            raise DownloadCancelled("Загрузка отменена пользователем.")

    def _target_dir(self) -> Path:
        return {"mod": mods_directory(self.instance_dir), "resourcepack": self.instance_dir / "resourcepacks",
                "shader": self.instance_dir / "shaderpacks",
                "modpack": self.instance_dir / ".fiercy-downloads"}[self.project_type]

    def _download_one(self, client: CurseForgeClient, mod_id: int, file: dict, title: str, page: str) -> str:
        self._check()
        name = _safe_filename(file.get("fileName", "file.jar"))
        suffix = {"mod": ".jar", "modpack": ".zip"}.get(self.project_type)
        if suffix and not name.lower().endswith(suffix):
            raise CurseForgeError(f"Файл «{name}» не подходит для типа «{self.project_type}».")
        url = client.download_url(mod_id, file, title, page)
        folder = self._target_dir()
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / name
        self.progress.emit(f"Скачивание {name}…")
        try:
            saved = _download_verified(url, target, file_hashes(file), max_size=1024 * 1024 * 1024,
                                       cancel_event=self.cancel_event,
                                       progress=lambda m: self.progress.emit(f"{name}: {m}"),
                                       download_control=self.download_control, rate_limiter=self.rate_limiter)
        except Exception:
            safe_unlink(target, logger=log, description="частичный файл CurseForge")
            raise
        return str(saved)

    def run(self):
        installed: list[str] = []
        warnings: list[str] = []
        try:
            if not self.project_id.isdigit():
                raise CurseForgeError("Некорректный ID проекта CurseForge.")
            client = CurseForgeClient()
            mod_id = int(self.project_id)
            raw = client.mod(mod_id)
            title = str(raw.get("name", mod_id))
            page = str((raw.get("links") or {}).get("websiteUrl", ""))
            if raw.get("allowModDistribution") is False:
                raise RestrictedFile(title, page)
            if self.version_id.isdigit():
                chosen = client.file(mod_id, int(self.version_id))
            else:
                candidates = pick_files(client.files(mod_id, self.game_version, self.loader), self.game_version,
                                        self.loader, self.project_type)
                if not candidates:
                    raise CurseForgeError("Нет файла, совместимого с версией игры и загрузчиком этой сборки.")
                chosen = candidates[0]
            installed.append(self._download_one(client, mod_id, chosen, title, page))
            if self.project_type == "mod":
                seen = {mod_id}
                queue = [int(d["modId"]) for d in chosen.get("dependencies", [])
                         if isinstance(d, dict) and d.get("relationType") == 3 and str(d.get("modId", "")).isdigit()]
                while queue and len(seen) < 24:
                    self._check()
                    dep_id = queue.pop(0)
                    if dep_id in seen:
                        continue
                    seen.add(dep_id)
                    try:
                        dep_raw = client.mod(dep_id)
                        dep_title = str(dep_raw.get("name", dep_id))
                        dep_page = str((dep_raw.get("links") or {}).get("websiteUrl", ""))
                        dep_files = pick_files(client.files(dep_id, self.game_version, self.loader),
                                               self.game_version, self.loader)
                        if not dep_files:
                            raise CurseForgeError("нет совместимого файла")
                        installed.append(self._download_one(client, dep_id, dep_files[0], dep_title, dep_page))
                        queue += [int(d["modId"]) for d in dep_files[0].get("dependencies", [])
                                  if isinstance(d, dict) and d.get("relationType") == 3 and str(d.get("modId", "")).isdigit()]
                    except DownloadCancelled:
                        raise
                    except Exception as exc:
                        warnings.append(f"Зависимость {dep_id}: {exc}")
            if warnings:
                self.warnings.emit(warnings)
            self.completed.emit(installed)
        except DownloadCancelled:
            for path in installed:
                Path(path).unlink(missing_ok=True)
            self.cancelled.emit()
        except Exception as exc:
            log.warning("CurseForge установка: %s", exc)
            for path in installed:
                Path(path).unlink(missing_ok=True)
            self.failed.emit(str(exc))
