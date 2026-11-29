"""Моды Modrinth/CurseForge и локальные операции с папкой mods профиля."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import time
import tempfile
import uuid
import threading
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit, urljoin

import requests
from PyQt5.QtCore import QThread, pyqtSignal

from update_download import DownloadCancelled
from file_utils import close_file_descriptor, safe_unlink
from version import USER_AGENT

log = logging.getLogger("fiercy.mods")
MODRINTH_API = "https://api.modrinth.com/v2"
CURSEFORGE_API = "https://api.curseforge.com/v1"


def _safe_modrinth_get(url: str, **kwargs):
    """Follow downloads only to known Modrinth/CurseForge HTTPS hosts."""
    allowed = ("cdn.modrinth.com", "modrinth.com", "mediafilez.forgecdn.net",
               "edge.forgecdn.net", "curseforge.com")
    current = str(url)
    for _ in range(6):
        parsed = urlsplit(current)
        host = (parsed.hostname or "").lower().rstrip(".")
        if parsed.scheme != "https" or parsed.username or parsed.password or not any(
                host == domain or host.endswith("." + domain) for domain in allowed):
            raise ValueError(f"Загрузка с недоверенного домена запрещена: {host or 'unknown'}")
        response = requests.get(current, allow_redirects=False, **kwargs)
        if response.status_code not in {301, 302, 303, 307, 308}:
            return response
        location = response.headers.get("Location")
        close = getattr(response, "close", None)
        if callable(close):
            close()
        if not location:
            raise ValueError("Сервер загрузки вернул пустое перенаправление.")
        current = urljoin(current, location)
    raise ValueError("Слишком много перенаправлений при загрузке файла.")


def mods_directory(instance_dir: str | Path) -> Path:
    path = Path(instance_dir).expanduser().resolve() / "mods"
    path.mkdir(parents=True, exist_ok=True)
    return path


def list_mod_files(instance_dir: str | Path) -> list[dict]:
    folder = mods_directory(instance_dir)
    output = []
    for path in sorted(folder.iterdir(), key=lambda item: item.name.casefold()):
        if not path.is_file() or not (path.name.lower().endswith(".jar") or path.name.lower().endswith(".jar.disabled")):
            continue
        disabled = path.name.lower().endswith(".disabled")
        output.append({"name": path.name, "path": str(path), "enabled": not disabled,
                       "size": path.stat().st_size})
    return output


def set_mod_enabled(instance_dir: str | Path, filename: str, enabled: bool) -> Path:
    folder = mods_directory(instance_dir)
    source = (folder / Path(filename).name).resolve()
    if source.parent != folder or not source.is_file():
        raise ValueError("Файл мода не найден в папке текущего профиля.")
    if enabled and source.name.lower().endswith(".jar.disabled"):
        target = source.with_name(source.name[:-9])
    elif not enabled and source.name.lower().endswith(".jar"):
        target = source.with_name(source.name + ".disabled")
    else:
        return source
    if target.exists():
        raise FileExistsError(f"Файл уже существует: {target.name}")
    source.rename(target)
    return target


def add_local_mods(instance_dir: str | Path, files: list[str]) -> list[Path]:
    folder = mods_directory(instance_dir)
    added: list[Path] = []
    for raw in files:
        source = Path(raw).expanduser().resolve()
        if not source.is_file() or source.suffix.lower() != ".jar":
            continue
        target = folder / source.name
        if target.exists():
            target = folder / f"{source.stem}-{int(time.time())}{source.suffix}"
        shutil.copy2(source, target)
        added.append(target)
    return added


def _safe_filename(name: str) -> str:
    name = Path(str(name).replace("\\", "/")).name
    name = re.sub(r"[^A-Za-z0-9._+() -]", "_", name).strip(" .")
    if not name or name in (".", "..") or len(name) > 180:
        raise ValueError("Сервис модов вернул некорректное имя файла.")
    return name


def _download_verified(url: str, destination: Path, hashes: dict | None = None,
                       max_size: int = 500 * 1024 * 1024,
                       cancel_event: threading.Event | None = None,
                       progress=None, download_control=None, rate_limiter=None) -> Path:
    """Download to a unique temporary file, verify hashes, then atomically replace.

    Transient CDN timeouts are retried. Temporary-file cleanup is Windows-safe and
    deliberately cannot mask the original timeout with WinError 32.
    """
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("Мод должен загружаться по защищённой HTTPS-ссылке.")
    allowed = ("cdn.modrinth.com", "mediafilez.forgecdn.net", "edge.forgecdn.net", "curseforge.com")
    if not any(parsed.hostname == host or parsed.hostname.endswith("." + host) for host in allowed):
        raise ValueError(f"Неизвестный домен загрузки мода: {parsed.hostname}")

    expected_hashes = {}
    if isinstance(hashes, dict):
        for algorithm in ("sha512", "sha1", "sha256"):
            expected = str(hashes.get(algorithm, "")).strip().lower()
            if expected:
                expected_hashes[algorithm] = expected

    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    last_network_error = None

    for attempt in range(1, 4):
        fd, temp_name = tempfile.mkstemp(
            prefix=f".{destination.name}.fiercy-download-", suffix=".part",
            dir=str(destination.parent),
        )
        temp = Path(temp_name)
        written = 0
        total = 0
        started = time.monotonic()
        last_report = started
        digesters = {name: hashlib.new(name) for name in expected_hashes}
        try:
            if cancel_event is not None and cancel_event.is_set():
                raise DownloadCancelled("Загрузка отменена пользователем.")
            with _safe_modrinth_get(
                url, stream=True, timeout=(12, 90),
                headers={"User-Agent": USER_AGENT, "Accept-Encoding": "identity"},
            ) as response:
                response.raise_for_status()
                final = urlsplit(str(response.url))
                final_host = (final.hostname or "").lower().rstrip(".")
                if final.scheme != "https" or not any(
                    final_host == domain or final_host.endswith("." + domain)
                    for domain in ("cdn.modrinth.com", "modrinth.com", "mediafilez.forgecdn.net",
                                   "edge.forgecdn.net", "curseforge.com")
                ):
                    raise ValueError("Файл перенаправлен на недоверенный домен.")
                total = int(response.headers.get("Content-Length", "0") or 0)
                if total > max_size:
                    raise ValueError("Файл мода превышает лимит 500 МБ.")
                with os.fdopen(fd, "wb") as output:
                    fd = -1
                    for chunk in response.iter_content(256 * 1024):
                        if cancel_event is not None and cancel_event.is_set():
                            raise DownloadCancelled("Загрузка отменена пользователем.")
                        if not chunk:
                            continue
                        if download_control is not None:
                            download_control.checkpoint(len(chunk), rate_limiter)
                        written += len(chunk)
                        if written > max_size:
                            raise ValueError("Файл мода превышает лимит 500 МБ.")
                        output.write(chunk)
                        for digest in digesters.values():
                            digest.update(chunk)
                        now = time.monotonic()
                        if progress and (now - last_report >= 0.2 or (total and written >= total)):
                            speed = written / max(now - started, 0.001) / 1048576
                            amount = (f"{written / 1048576:.1f}/{total / 1048576:.1f} МБ"
                                      if total else f"{written / 1048576:.1f} МБ")
                            pct_label = f"{int(written * 100 / total)}% · " if total else ""
                            progress(f"{pct_label}{amount} · {speed:.2f} МБ/с")
                            last_report = now

            if total and written != total:
                raise requests.exceptions.ChunkedEncodingError(
                    f"Файл скачан не полностью: {written} из {total} байт."
                )
            if written == 0:
                raise ValueError("Сервис вернул пустой файл мода.")
            for algorithm, expected in expected_hashes.items():
                if digesters[algorithm].hexdigest().lower() != expected:
                    raise ValueError(f"Контрольная сумма {algorithm.upper()} не совпала для {destination.name}.")
            if progress:
                elapsed = max(time.monotonic() - started, 0.001)
                amount = (f"{written / 1048576:.1f}/{total / 1048576:.1f} МБ"
                          if total else f"{written / 1048576:.1f} МБ")
                progress(f"100% · {amount} · {written / elapsed / 1048576:.2f} МБ/с")
            os.replace(temp, destination)
            return destination
        except DownloadCancelled:
            if fd >= 0:
                close_file_descriptor(fd)
                fd = -1
            safe_unlink(temp, logger=log, description="временный файл загрузки мода")
            raise
        except requests.exceptions.RequestException as exc:
            last_network_error = exc
            if fd >= 0:
                close_file_descriptor(fd)
                fd = -1
            safe_unlink(temp, logger=log, description="временный файл загрузки мода")
            if attempt >= 3:
                raise
            message = f"Связь с CDN прервалась. Повторяем загрузку ({attempt + 1}/3)…"
            if progress:
                progress(message)
            log.warning("Mod file download attempt %s/3 failed for %s: %s", attempt, destination.name, exc)
            delay = 1.0 * attempt
            if cancel_event is not None:
                if cancel_event.wait(delay):
                    raise DownloadCancelled("Загрузка отменена пользователем.")
            else:
                time.sleep(delay)
        except Exception as exc:
            if fd >= 0:
                close_file_descriptor(fd)
                fd = -1
            removed = safe_unlink(temp, logger=log, description="временный файл загрузки мода")
            if not removed and hasattr(exc, "add_note"):
                exc.add_note(f"Временный файл не удалось удалить из-за блокировки Windows: {temp}")
            raise
        finally:
            if fd >= 0:
                try:
                    os.close(fd)
                except OSError:
                    pass

    if last_network_error is not None:
        raise last_network_error
    raise RuntimeError(f"Не удалось загрузить файл мода: {destination.name}")


class ModrinthSearchWorker(QThread):
    """Постраничный каталог проектов Modrinth; пустой запрос = популярные проекты."""
    loaded = pyqtSignal(dict)
    failed = pyqtSignal(str)

    def __init__(self, query: str = "", game_version: str = "", loader: str = "",
                 project_type: str = "mod", sort: str = "downloads", offset: int = 0,
                 limit: int = 48, parent=None):
        super().__init__(parent)
        self.query = query.strip()
        self.game_version = game_version.strip()
        self.loader = loader.strip().lower()
        self.project_type = project_type.strip().lower()
        self.sort = sort if sort in {"relevance", "downloads", "follows", "newest", "updated"} else "downloads"
        self.offset = max(0, int(offset))
        self.limit = max(1, min(100, int(limit)))

    def run(self):
        try:
            supported_types = {"mod", "resourcepack", "shader", "modpack"}
            if self.project_type not in supported_types:
                raise ValueError("Неизвестный тип контента Modrinth.")
            facets = [[f"project_type:{self.project_type}"]]
            if self.game_version:
                facets.append([f"versions:{self.game_version}"])
            # Для модов ограничиваем выдачу одновременно версией Minecraft и
            # загрузчиком активной сборки. Modrinth индексирует loader как category.
            if self.project_type == "mod" and self.loader in {"fabric", "forge", "neoforge", "quilt"}:
                facets.append([f"categories:{self.loader}"])
            params = {
                "facets": json.dumps(facets),
                "limit": self.limit,
                "offset": self.offset,
                "index": self.sort,
            }
            if self.query:
                params["query"] = self.query
            response = requests.get(
                f"{MODRINTH_API}/search", params=params,
                timeout=(8, 25), headers={"User-Agent": USER_AGENT},
            )
            response.raise_for_status()
            data = response.json()
            hits = data.get("hits", []) if isinstance(data, dict) else []
            results = []
            for item in hits:
                project_id = str(item.get("project_id", "")).strip()
                if not project_id:
                    continue
                results.append({
                    "project_id": project_id,
                    "title": str(item.get("title", "Без названия")),
                    "description": str(item.get("description", ""))[:500],
                    "downloads": int(item.get("downloads", 0) or 0),
                    "follows": int(item.get("follows", 0) or 0),
                    "author": str(item.get("author", "")),
                    "icon_url": str(item.get("icon_url", "") or ""),
                    "categories": list(item.get("display_categories", []) or item.get("categories", [])),
                    "slug": str(item.get("slug", "")),
                    "project_type": self.project_type,
                    "versions": list(item.get("versions", []) or []),
                    "date_modified": str(item.get("date_modified", "") or ""),
                })
            total_hits = int(data.get("total_hits", len(results)) or len(results)) if isinstance(data, dict) else len(results)
            self.loaded.emit({
                "results": results,
                "total_hits": total_hits,
                "offset": self.offset,
                "limit": self.limit,
            })
        except Exception as exc:
            log.exception("Modrinth search failed")
            self.failed.emit(f"Modrinth не смог загрузить каталог: {exc}")


class ModrinthProjectDetailsWorker(QThread):
    """Загружает полную карточку проекта, галерею и совместимые версии."""
    loaded = pyqtSignal(dict)
    failed = pyqtSignal(str)

    def __init__(self, project_id: str, game_version: str = "", loader: str = "",
                 project_type: str = "mod", parent=None):
        super().__init__(parent)
        self.project_id = str(project_id).strip()
        self.game_version = str(game_version).strip()
        self.loader = str(loader).strip().lower()
        self.project_type = str(project_type).strip().lower()

    def run(self):
        try:
            if not re.fullmatch(r"[A-Za-z0-9_-]{2,64}", self.project_id):
                raise ValueError("Некорректный ID проекта Modrinth.")
            headers = {"User-Agent": USER_AGENT}
            response = requests.get(f"{MODRINTH_API}/project/{self.project_id}",
                                    timeout=(8, 25), headers=headers)
            response.raise_for_status()
            project = response.json()
            if not isinstance(project, dict) or str(project.get("id", self.project_id)) != self.project_id:
                raise ValueError("Modrinth вернул неправильные данные проекта.")
            params = {}
            if self.game_version:
                params["game_versions"] = json.dumps([self.game_version])
            if self.project_type == "mod" and self.loader and self.loader != "vanilla":
                params["loaders"] = json.dumps([self.loader])
            versions_response = requests.get(
                f"{MODRINTH_API}/project/{self.project_id}/version", params=params,
                timeout=(8, 25), headers=headers,
            )
            versions_response.raise_for_status()
            versions = versions_response.json()
            if not isinstance(versions, list):
                versions = []
            versions = [item for item in versions if isinstance(item, dict)]
            self.loaded.emit({"project": project, "versions": versions})
        except Exception as exc:
            log.exception("Modrinth project details failed")
            self.failed.emit(f"Не удалось открыть страницу проекта Modrinth: {exc}")


class ModrinthImageWorker(QThread):
    """Загружает только изображения с CDN Modrinth для карточек и галереи."""
    loaded = pyqtSignal(bytes)
    failed = pyqtSignal(str)

    def __init__(self, url: str, parent=None):
        super().__init__(parent)
        self.url = str(url).strip()

    @staticmethod
    def _allowed_host(host: str) -> bool:
        host = (host or "").lower().rstrip(".")
        return host == "modrinth.com" or host.endswith(".modrinth.com")

    def run(self):
        try:
            parsed = urlsplit(self.url)
            if parsed.scheme != "https" or not self._allowed_host(parsed.hostname or ""):
                raise ValueError("Изображение должно находиться на HTTPS-CDN Modrinth.")
            with _safe_modrinth_get(self.url, stream=True, timeout=(5, 20),
                                    headers={"User-Agent": USER_AGENT}) as response:
                response.raise_for_status()
                final_url = urlsplit(str(response.url))
                if final_url.scheme != "https" or not self._allowed_host(final_url.hostname or ""):
                    raise ValueError("Ссылка изображения перенаправила на посторонний домен.")
                if not response.headers.get("Content-Type", "").lower().startswith("image/"):
                    raise ValueError("Modrinth вернул не изображение.")
                length = int(response.headers.get("Content-Length", "0") or 0)
                if length > 8 * 1024 * 1024:
                    raise ValueError("Изображение превышает 8 МБ.")
                payload = bytearray()
                for chunk in response.iter_content(64 * 1024):
                    if chunk:
                        payload.extend(chunk)
                        if len(payload) > 8 * 1024 * 1024:
                            raise ValueError("Изображение превышает 8 МБ.")
                if not payload:
                    raise ValueError("Изображение пустое.")
                self.loaded.emit(bytes(payload))
        except Exception as exc:
            self.failed.emit(str(exc))


class ModrinthInstallWorker(QThread):
    completed = pyqtSignal(list)
    failed = pyqtSignal(str)
    progress = pyqtSignal(str)
    warnings = pyqtSignal(list)
    cancelled = pyqtSignal()

    def __init__(self, project_id: str, game_version: str, loader: str,
                 instance_dir: str, project_type: str = "mod", version_id: str = "", parent=None,
                 download_control=None, rate_limiter=None):
        super().__init__(parent)
        self.project_id = str(project_id).strip()
        self.game_version = str(game_version).strip()
        self.loader = str(loader).strip().lower()
        self.instance_dir = Path(instance_dir)
        self.project_type = str(project_type or "mod").strip().lower()
        self.version_id = str(version_id or "").strip()
        self.download_control = download_control
        self.rate_limiter = rate_limiter
        self.cancel_event = (download_control.cancel_event if download_control is not None
                             else threading.Event())

    def cancel(self) -> None:
        if self.download_control is not None:
            self.download_control.cancel()
        else:
            self.cancel_event.set()

    def pause(self) -> None:
        if self.download_control is not None:
            self.download_control.pause()

    def resume(self) -> None:
        if self.download_control is not None:
            self.download_control.resume()

    def _check_cancelled(self) -> None:
        if self.download_control is not None:
            self.download_control.checkpoint(0, self.rate_limiter)
        elif self.cancel_event.is_set():
            raise DownloadCancelled("Загрузка отменена пользователем.")

    def _request_version(self, dependency: dict) -> dict:
        self._check_cancelled()
        version_id = str(dependency.get("version_id") or "").strip()
        project_id = str(dependency.get("project_id") or "").strip()
        headers = {"User-Agent": USER_AGENT}
        if version_id:
            response = requests.get(
                f"{MODRINTH_API}/version/{version_id}", timeout=(8, 25), headers=headers,
            )
            response.raise_for_status()
            version = response.json()
            if self.game_version and self.game_version not in version.get("game_versions", []):
                raise RuntimeError("Выбранная версия или обязательная зависимость не поддерживает Minecraft этой сборки.")
            loaders = [str(item).lower() for item in version.get("loaders", [])]
            if self.project_type == "mod" and self.loader and self.loader != "vanilla" and loaders and self.loader not in loaders:
                raise RuntimeError("Выбранная версия или обязательная зависимость не поддерживает загрузчик этой сборки.")
            return version
        if not project_id:
            raise RuntimeError("Modrinth указал обязательную зависимость без project_id/version_id.")
        params = {"game_versions": json.dumps([self.game_version])} if self.game_version else {}
        if self.project_type == "mod" and self.loader and self.loader != "vanilla":
            params["loaders"] = json.dumps([self.loader])
        response = requests.get(
            f"{MODRINTH_API}/project/{project_id}/version", params=params,
            timeout=(8, 25), headers=headers,
        )
        response.raise_for_status()
        versions = response.json()
        if not versions:
            raise RuntimeError(f"Не найдена обязательная зависимость Modrinth: {project_id}.")
        return next((item for item in versions if item.get("version_type") == "release"), versions[0])

    def _install_single_file(self, version: dict) -> list[str]:
        self._check_cancelled()
        files = [f for f in version.get("files", []) if isinstance(f, dict) and f.get("url")]
        if not files:
            raise RuntimeError("У выбранной версии Modrinth нет файлов для установки.")
        primary = next((f for f in files if f.get("primary")), files[0])
        filename = _safe_filename(primary.get("filename", "download"))
        if self.project_type == "mod":
            if not filename.lower().endswith(".jar"):
                primary = next((f for f in files if str(f.get("filename", "")).lower().endswith(".jar")), None)
                if not primary:
                    raise RuntimeError("У выбранной версии мода нет JAR-файла.")
                filename = _safe_filename(primary.get("filename", "mod.jar"))
            target_dir = mods_directory(self.instance_dir)
        elif self.project_type == "resourcepack":
            target_dir = self.instance_dir / "resourcepacks"
        elif self.project_type == "shader":
            target_dir = self.instance_dir / "shaderpacks"
        elif self.project_type == "modpack":
            target_dir = self.instance_dir / ".fiercy-downloads"
            if not filename.lower().endswith(".mrpack"):
                raise RuntimeError("Modrinth-сборка должна быть файлом .mrpack.")
        else:
            raise RuntimeError("Этот тип проекта пока не поддерживается для установки.")
        target_dir.mkdir(parents=True, exist_ok=True)
        version_token = re.sub(r"[^A-Za-z0-9]", "", str(version.get("id") or self.version_id or self.project_id))[:10]
        stem, suffix = Path(filename).stem, Path(filename).suffix
        target = None
        reservation_fd = None
        # Резервируем итоговое имя через O_EXCL: несколько параллельных
        # установок не смогут перезаписать файл друг друга.
        for attempt in range(32):
            if attempt == 0:
                candidate_name = filename
            elif attempt == 1:
                candidate_name = f"{stem}-{version_token or uuid.uuid4().hex[:8]}{suffix}"
            else:
                candidate_name = f"{stem}-{version_token or 'version'}-{uuid.uuid4().hex[:6]}{suffix}"
            candidate = target_dir / candidate_name
            try:
                reservation_fd = os.open(str(candidate), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                target = candidate
                break
            except FileExistsError:
                continue
        if target is None or reservation_fd is None:
            raise RuntimeError(f"Не удалось подобрать свободное имя файла для {filename}.")
        os.close(reservation_fd)
        self.progress.emit(f"Скачивание {target.name}…")
        try:
            saved = _download_verified(primary["url"], target, primary.get("hashes", {}),
                                       max_size=1024 * 1024 * 1024,
                                       cancel_event=self.cancel_event,
                                       progress=lambda message: self.progress.emit(
                                           f"{target.name}: {message}"
                                       ), download_control=self.download_control,
                                       rate_limiter=self.rate_limiter)
            return [str(saved)]
        except Exception:
            safe_unlink(target, logger=log, description="резервный файл установки мода")
            raise

    def run(self):
        installed: list[str] = []
        try:
            self._check_cancelled()
            if self.project_type not in {"mod", "resourcepack", "shader", "modpack"}:
                raise RuntimeError("Неподдерживаемый тип проекта Modrinth.")
            if self.project_type == "mod":
                queue = [{"version_id": self.version_id, "_main_project": True}] if self.version_id else [
                    {"project_id": self.project_id, "_main_project": True}
                ]
                seen: set[str] = set()
                dependency_warnings: list[str] = []
                while queue:
                    self._check_cancelled()
                    if len(seen) >= 32:
                        dependency_warnings.append("Достигнут лимит 32 обязательных зависимостей; остальные пропущены.")
                        break
                    dependency = queue.pop(0)
                    identity = str(dependency.get("version_id") or dependency.get("project_id") or "").strip()
                    if not identity or identity in seen:
                        continue
                    seen.add(identity)
                    is_main = bool(dependency.get("_main_project"))
                    try:
                        version = self._request_version(dependency)
                    except DownloadCancelled:
                        raise
                    except Exception as exc:
                        if is_main:
                            raise
                        warning = f"Не удалось получить обязательную зависимость {identity}: {exc}"
                        dependency_warnings.append(warning)
                        self.progress.emit(f"Зависимость {identity} недоступна — продолжаем установку основного мода…")
                        log.warning("Пропускаем недоступную зависимость Modrinth %s: %s", identity, exc)
                        continue
                    version_id = str(version.get("id", ""))
                    if version_id:
                        seen.add(version_id)
                    try:
                        installed.extend(self._install_single_file(version))
                    except DownloadCancelled:
                        raise
                    except Exception as exc:
                        if is_main:
                            raise
                        warning = f"Не удалось скачать зависимость {identity}: {exc}"
                        dependency_warnings.append(warning)
                        self.progress.emit(f"Не удалось скачать зависимость {identity} — продолжаем…")
                        log.warning("Пропускаем файл зависимости Modrinth %s: %s", identity, exc)
                        continue
                    for child in version.get("dependencies", []):
                        if not isinstance(child, dict) or child.get("dependency_type") != "required":
                            continue
                        child = dict(child)
                        child["_required_dependency"] = True
                        child_id = str(child.get("version_id") or child.get("project_id") or "").strip()
                        if child_id and child_id not in seen:
                            queue.append(child)
                if not installed:
                    raise RuntimeError("Не удалось скачать основной файл мода Modrinth.")
                if dependency_warnings:
                    self.warnings.emit(dependency_warnings)
                self.completed.emit(installed)
            else:
                version = self._request_version({"version_id": self.version_id} if self.version_id else
                                                {"project_id": self.project_id})
                installed = self._install_single_file(version)
                self.completed.emit(installed)
        except DownloadCancelled:
            for saved_path in installed:
                try:
                    Path(saved_path).unlink(missing_ok=True)
                except OSError:
                    log.warning("Не удалось удалить частично установленный файл: %s", saved_path)
            self.cancelled.emit()
        except Exception as exc:
            log.exception("Modrinth install failed")
            self.failed.emit(str(exc))


class CurseForgeSearchWorker(QThread):
    loaded = pyqtSignal(list)
    failed = pyqtSignal(str)

    def __init__(self, query: str, game_version: str, loader: str, api_key: str, parent=None):
        super().__init__(parent)
        self.query, self.game_version, self.loader, self.api_key = query.strip(), game_version.strip(), loader.lower(), api_key.strip()

    def run(self):
        try:
            if not self.api_key:
                raise RuntimeError("Для CurseForge нужен собственный API key. Его можно сохранить в настройках интеграции.")
            loader_types = {"forge": 1, "fabric": 4, "quilt": 5, "neoforge": 6}
            params = {"gameId": 432, "classId": 6, "searchFilter": self.query,
                      "pageSize": 30, "sortField": 2, "sortOrder": "desc"}
            if self.game_version:
                params["gameVersion"] = self.game_version
            if self.loader in loader_types:
                params["modLoaderType"] = loader_types[self.loader]
            response = requests.get(f"{CURSEFORGE_API}/mods/search", params=params,
                                    headers={"x-api-key": self.api_key, "Accept": "application/json",
                                             "User-Agent": USER_AGENT}, timeout=(8, 25))
            response.raise_for_status()
            results = []
            for item in response.json().get("data", []):
                results.append({"project_id": str(item.get("id", "")),
                                "title": str(item.get("name", "Без названия")),
                                "description": str(item.get("summary", ""))[:240],
                                "downloads": int(item.get("downloadCount", 0) or 0),
                                "source": "curseforge"})
            self.loaded.emit(results)
        except Exception as exc:
            log.exception("CurseForge search failed")
            self.failed.emit(str(exc))


class CurseForgeInstallWorker(QThread):
    completed = pyqtSignal(list)
    failed = pyqtSignal(str)
    progress = pyqtSignal(str)

    def __init__(self, project_id: str, game_version: str, loader: str,
                 instance_dir: str, api_key: str, parent=None):
        super().__init__(parent)
        self.project_id, self.game_version, self.loader = str(project_id), game_version, loader.lower()
        self.instance_dir, self.api_key = Path(instance_dir), api_key.strip()

    def run(self):
        try:
            if not self.api_key:
                raise RuntimeError("Не настроен API key CurseForge.")
            loader_types = {"forge": 1, "fabric": 4, "quilt": 5, "neoforge": 6}
            params = {"gameVersion": self.game_version, "pageSize": 20, "sortField": 4, "sortOrder": "desc"}
            if self.loader in loader_types:
                params["modLoaderType"] = loader_types[self.loader]
            headers = {"x-api-key": self.api_key, "Accept": "application/json", "User-Agent": USER_AGENT}
            response = requests.get(f"{CURSEFORGE_API}/mods/{self.project_id}/files", params=params,
                                    headers=headers, timeout=(8, 25))
            response.raise_for_status()
            files = response.json().get("data", [])
            if not files:
                raise RuntimeError("CurseForge не нашёл совместимый файл для этой версии.")
            file_info = files[0]
            file_id = str(file_info.get("id", ""))
            url_response = requests.get(f"{CURSEFORGE_API}/mods/{self.project_id}/files/{file_id}/download-url",
                                        headers=headers, timeout=(8, 20))
            url_response.raise_for_status()
            download_url = url_response.json().get("data")
            if not download_url:
                raise RuntimeError("CurseForge не вернул публичный URL файла. Возможно, файл недоступен для сторонней загрузки.")
            filename = _safe_filename(file_info.get("fileName", "curseforge-mod.jar"))
            if not filename.lower().endswith(".jar"):
                raise RuntimeError("Выбранный файл CurseForge не является JAR-модом.")
            hashes = {}
            for item in file_info.get("hashes", []):
                algo = item.get("algo")
                value = item.get("value")
                if algo == 1:
                    hashes["sha1"] = value
                elif algo == 2:
                    hashes["md5"] = value
            self.progress.emit(f"Загрузка {filename} с CurseForge…")
            target = mods_directory(self.instance_dir) / filename
            saved = _download_verified(download_url, target, hashes)
            self.completed.emit([str(saved)])
        except Exception as exc:
            log.exception("CurseForge install failed")
            self.failed.emit(str(exc))
