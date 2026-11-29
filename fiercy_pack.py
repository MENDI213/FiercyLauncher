"""One-time FiercyZombi installation and explicit settings restore.

The launcher consumes a manifest generated in MENDI213/FiercyZombi by the
repository's GitHub Actions workflow. Pack files are installed once and never
silently replaced on normal game launches; settings can be restored separately.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
import tempfile
from pathlib import Path
from urllib.parse import urlparse

import requests
from PyQt5.QtCore import QThread, pyqtSignal

from download_control import DownloadTaskControl
from minecraft_service import _callback, install_neoforge_profile, resolve_java
from neoforge_support import find_installed_neoforge_version
from update_download import DownloadCancelled
from file_utils import close_file_descriptor, safe_unlink
from version import LAUNCHER_NAME, LAUNCHER_VERSION, USER_AGENT

log = logging.getLogger("fiercy.pack")

from fiercy_pack_manifest import (
    PACK_OWNER, PACK_REPO, PACK_BRANCH, PACK_ID, PACK_NAME, PACK_MANIFEST_NAME,
    PACK_DEFAULT_MINECRAFT, PACK_DEFAULT_LOADER, PACK_DEFAULT_LOADER_VERSION,
    PACK_REPOSITORY_URL, PACK_MANIFEST_URL, PACK_RAW_PREFIX, MANAGED_ROOTS,
    MANAGED_ROOT_FILES,
    is_settings_pack_path,
    MAX_MANIFEST_FILES, MAX_FILE_SIZE, CHUNK_SIZE, FiercyPackError,
    normalise_pack_path, validate_pack_manifest, sha256_file, _safe_destination,
    _atomic_json_write, _load_managed_state,
)

def fetch_pack_manifest(cache_path: Path, session: requests.Session | None = None) -> tuple[dict, bool, str]:
    """Fetch the latest manifest; fall back only to a previously validated cache."""
    client = session or requests.Session()
    try:
        response = client.get(
            PACK_MANIFEST_URL,
            timeout=(8, 25),
            headers={"User-Agent": USER_AGENT or f"{LAUNCHER_NAME}/{LAUNCHER_VERSION}",
                     "Accept": "application/json"},
        )
        response.raise_for_status()
        payload = response.json()
        manifest = validate_pack_manifest(payload)
        _atomic_json_write(cache_path, payload)
        return manifest, False, ""
    except (requests.RequestException, ValueError, UnicodeError, FiercyPackError) as remote_error:
        if not cache_path.is_file():
            raise FiercyPackError(
                "Не удалось получить манифест FiercyZombi с GitHub и нет локального кэша. "
                "Добавь файлы FiercyZombi setup kit в репозиторий и дождись успешного workflow. "
                f"Подробности: {remote_error}"
            ) from remote_error
        try:
            cached_payload = json.loads(cache_path.read_text(encoding="utf-8"))
            cached = validate_pack_manifest(cached_payload)
        except (OSError, ValueError, UnicodeError, FiercyPackError) as cache_error:
            raise FiercyPackError(
                "GitHub недоступен, а сохранённый манифест FiercyZombi повреждён. "
                f"Удалять файлы сборки не будем. Подробности: {cache_error}"
            ) from cache_error
        warning = f"GitHub недоступен; использован сохранённый манифест от {cached.get('generated_at') or 'неизвестной даты'}."
        log.warning("%s Причина: %s", warning, remote_error)
        return cached, True, warning
    finally:
        if session is None:
            client.close()




class FiercyPackSyncWorker(QThread):
    """Sync FiercyZombi files and optionally prepare Minecraft + NeoForge runtime."""
    progress = pyqtSignal(int, str)
    completed = pyqtSignal(dict)
    failed = pyqtSignal(str)
    cancelled = pyqtSignal()

    def __init__(self, game_root: str | Path, instance_dir: str | Path,
                 java_path: str = "", auto_java: bool = True,
                 download_control: DownloadTaskControl | None = None,
                 rate_limiter=None, ensure_runtime: bool = True,
                 existing_install: bool = False, reset_settings: bool = False, parent=None):
        super().__init__(parent)
        self.game_root = Path(game_root).expanduser().resolve()
        self.instance_dir = Path(instance_dir).expanduser().resolve()
        self.java_path = str(java_path or "").strip()
        self.auto_java = bool(auto_java)
        self.download_control = download_control or DownloadTaskControl()
        self.rate_limiter = rate_limiter
        self.ensure_runtime = bool(ensure_runtime)
        self.existing_install = bool(existing_install)
        self.reset_settings = bool(reset_settings)
        self.cancel_event = self.download_control.cancel_event
        self._session = requests.Session()
        self._thread_local = threading.local()
        self._thread_sessions: list[requests.Session] = []
        self._thread_sessions_lock = threading.Lock()

    def _download_session(self) -> requests.Session:
        session = getattr(self._thread_local, "session", None)
        if session is None:
            session = requests.Session()
            self._thread_local.session = session
            with self._thread_sessions_lock:
                self._thread_sessions.append(session)
        return session

    def cancel(self) -> None:
        self.download_control.cancel()

    def pause(self) -> None:
        self.download_control.pause()

    def resume(self) -> None:
        self.download_control.resume()

    def _checkpoint(self, amount: int = 0) -> None:
        self.download_control.checkpoint(amount, self.rate_limiter)

    def _emit(self, percent: int, message: str) -> None:
        self._checkpoint(0)
        self.progress.emit(max(-1, min(100, int(percent))), str(message))

    def _prepare_runtime(self, pack: dict) -> str:
        import minecraft_launcher_lib as mll

        minecraft_version = pack["minecraft_version"]
        loader_version = pack["loader_version"]
        callback = _callback(self, self.rate_limiter)
        self.game_root.mkdir(parents=True, exist_ok=True)
        self.instance_dir.mkdir(parents=True, exist_ok=True)
        self._emit(1, f"Подготовка Minecraft {minecraft_version}…")

        # Vanilla metadata/assets/libraries are shared by all profiles. A first
        # launch must always have the Vanilla JSON before the official NeoForge
        # installer can create its child profile, even in fast pre-launch mode.
        vanilla_json = self.game_root / "versions" / minecraft_version / f"{minecraft_version}.json"
        if self.ensure_runtime or not vanilla_json.is_file():
            mll.install.install_minecraft_version(minecraft_version, str(self.game_root), callback=callback)

        expected_version_id = f"neoforge-{loader_version}"
        version_id = expected_version_id
        version_json = self.game_root / "versions" / expected_version_id / f"{expected_version_id}.json"
        java = resolve_java(minecraft_version, self.game_root, self.java_path, self.auto_java, callback)
        profile_is_valid = False
        if version_json.is_file():
            try:
                found_id = find_installed_neoforge_version(
                    self.game_root, minecraft_version, loader_version
                )
                # The pack pins one exact installer build. Never silently accept
                # a nearby/older profile merely because it has the same prefix.
                profile_is_valid = found_id == expected_version_id
                if profile_is_valid:
                    version_id = found_id
                else:
                    log.warning(
                        "NeoForge returned profile %s while %s was requested; reinstalling the pinned build.",
                        found_id, expected_version_id,
                    )
            except (OSError, RuntimeError, ValueError, json.JSONDecodeError) as exc:
                log.warning("Installed NeoForge profile %s is invalid and will be reinstalled: %s",
                            expected_version_id, exc)

        if not profile_is_valid:
            # Keep a bad profile for diagnostics rather than letting an old or
            # malformed JSON file block installation of the exact pinned build.
            version_dir = version_json.parent
            if version_dir.exists() and not version_dir.is_symlink():
                quarantine = version_dir.with_name(
                    f"{version_dir.name}.invalid-{int(time.time())}"
                )
                try:
                    version_dir.replace(quarantine)
                    log.warning("Moved invalid NeoForge profile to %s", quarantine)
                except OSError:
                    log.warning("Could not quarantine invalid NeoForge profile %s", version_dir,
                                exc_info=True)
            self._emit(12, f"Установка NeoForge {loader_version}…")
            version_id = install_neoforge_profile(
                minecraft_version, loader_version, self.game_root, java,
                callback=callback,
                progress=lambda text: self.progress.emit(-1, str(text)),
                cancel_event=self.cancel_event,
                download_control=self.download_control,
                rate_limiter=self.rate_limiter,
            )
            if version_id != expected_version_id:
                raise FiercyPackError(
                    f"NeoForge installer создал профиль {version_id}, но манифест требует "
                    f"точно {expected_version_id}. Старую версию запускать не будем."
                )
        elif self.ensure_runtime:
            self._emit(28, "Проверка библиотек Minecraft и NeoForge…")
            mll.install.install_minecraft_version(version_id, str(self.game_root), callback=callback)
        self._checkpoint(0)
        self._emit(34, "Игровой загрузчик готов.")
        return version_id

    def _download_one(self, entry: dict, total_bytes: int, initial_done: int,
                      progress_lock: threading.Lock, progress_state: dict) -> tuple[str, str, int]:
        relative = entry["path"]
        destination = _safe_destination(self.instance_dir, relative)
        destination.parent.mkdir(parents=True, exist_ok=True)
        errors = []
        for attempt in range(1, 4):
            self._checkpoint(0)
            fd, temp_name = tempfile.mkstemp(
                prefix=f".{destination.name}.fiercy-pack-", suffix=".part",
                dir=str(destination.parent),
            )
            temporary = Path(temp_name)
            written = 0
            started = time.monotonic()
            try:
                session = self._download_session()
                with session.get(entry["url"], stream=True, timeout=(10, 40), headers={
                    "User-Agent": USER_AGENT or f"{LAUNCHER_NAME}/{LAUNCHER_VERSION}",
                    "Accept": "application/octet-stream",
                    "Accept-Encoding": "identity",
                }) as response:
                    response.raise_for_status()
                    final = urlparse(str(response.url or entry["url"]))
                    allowed_hosts = {
                        "raw.githubusercontent.com",
                        "release-assets.githubusercontent.com",
                        "objects.githubusercontent.com",
                    }
                    if final.scheme != "https" or final.hostname not in allowed_hosts:
                        raise FiercyPackError(f"GitHub перенаправил {relative} на недоверенный адрес.")
                    content_length = int(response.headers.get("Content-Length", "0") or 0)
                    if content_length and content_length != entry["size"]:
                        raise FiercyPackError(f"Размер {relative} не совпадает с манифестом.")
                    digest = hashlib.sha256()
                    with os.fdopen(fd, "wb") as output:
                        fd = -1
                        for chunk in response.iter_content(CHUNK_SIZE):
                            self._checkpoint(len(chunk) if chunk else 0)
                            if not chunk:
                                continue
                            written += len(chunk)
                            if written > entry["size"]:
                                raise FiercyPackError(f"Файл {relative} оказался больше указанного в манифесте.")
                            digest.update(chunk)
                            output.write(chunk)
                            elapsed = max(time.monotonic() - started, 0.001)
                            current_speed = written / elapsed / 1048576
                            with progress_lock:
                                progress_state["downloaded"] += len(chunk)
                                combined = initial_done + progress_state["downloaded"]
                                total = max(1, total_bytes)
                                pct = min(99, int(combined * 100 / total))
                            self.progress.emit(
                                pct,
                                f"FiercyZombi · {relative} · {written / 1048576:.1f} МБ · {current_speed:.2f} МБ/с",
                            )
                if written != entry["size"]:
                    raise FiercyPackError(
                        f"Файл {relative} скачан не полностью: {written} из {entry['size']} байт."
                    )
                actual_hash = digest.hexdigest()
                if actual_hash != entry["sha256"]:
                    raise FiercyPackError(f"SHA-256 файла {relative} не совпал с манифестом.")
                self._checkpoint(0)
                os.replace(temporary, destination)
                return relative, actual_hash, written
            except DownloadCancelled:
                if fd >= 0:
                    close_file_descriptor(fd)
                    fd = -1
                safe_unlink(temporary, logger=log, description=f"временный файл сборки {relative}")
                raise
            except (requests.RequestException, OSError, ValueError, FiercyPackError) as exc:
                if fd >= 0:
                    close_file_descriptor(fd)
                    fd = -1
                errors.append(str(exc))
                # Bytes from a failed attempt must not inflate global progress.
                with progress_lock:
                    progress_state["downloaded"] = max(0, progress_state["downloaded"] - written)
                removed = safe_unlink(temporary, logger=log, description=f"временный файл сборки {relative}")
                if not removed:
                    log.warning("Оставлен заблокированный временный файл после ошибки %s: %s", exc, temporary)
                if isinstance(exc, FiercyPackError) and "SHA-256" in str(exc):
                    # An integrity failure is not made safe by retrying the same URL.
                    break
                if attempt < 3:
                    self._emit(-1, f"Повторная загрузка {relative} · попытка {attempt + 1}/3…")
                    time.sleep(attempt * 0.7)
            finally:
                if fd >= 0:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
        raise FiercyPackError(f"Не удалось загрузить {relative}: {' | '.join(errors[-3:])}")

    @staticmethod
    def _read_state_document(state_path: Path) -> dict:
        try:
            payload = json.loads(state_path.read_text(encoding="utf-8"))
            return payload if isinstance(payload, dict) else {}
        except (OSError, UnicodeError, json.JSONDecodeError):
            return {}

    @staticmethod
    def _is_settings_file(relative: str) -> bool:
        return is_settings_pack_path(relative)

    def _reset_pack_settings(self, manifest: dict) -> dict:
        """Restore only repository-provided settings; never touch mods/worlds."""
        entries = manifest["files"]
        state_path = self.instance_dir / ".fiercy" / "managed-fiercyzombi.json"
        settings_entries = [item for item in entries if self._is_settings_file(item["path"])]
        if not settings_entries:
            raise FiercyPackError(
                "В манифесте FiercyZombi пока нет файлов настроек. Добавь config/, "
                "defaultconfigs/, kubejs/ и/или options.txt в репозиторий и пересобери манифест."
            )
        total_bytes = sum(int(item["size"]) for item in settings_entries)
        progress_lock = threading.Lock()
        progress_state = {"downloaded": 0}
        self._emit(34, f"Сброс настроек FiercyZombi · {len(settings_entries)} файлов…")
        for index, entry in enumerate(settings_entries, 1):
            self._checkpoint(0)
            self._download_one(entry, total_bytes, 0, progress_lock, progress_state)
            self._emit(
                34 + int(64 * min(total_bytes, progress_state["downloaded"]) / max(total_bytes, 1)),
                f"Настройки восстановлены · {entry['path']} · {index}/{len(settings_entries)}",
            )
        state_document = self._read_state_document(state_path)
        state_document.update({
            "schema_version": 2,
            "pack_id": PACK_ID,
            "settings_reset_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        })
        _atomic_json_write(state_path, state_document)
        self._emit(100, "Настройки FiercyZombi восстановлены из GitHub.")
        return {
            "settings_reset": True,
            "settings_files_reset": len(settings_entries),
            "files_downloaded": len(settings_entries),
        }

    def _install_content_once(self, manifest: dict, stale_manifest: bool, stale_warning: str) -> dict:
        """Install the pack baseline once; never diff or replace it on game launch.

        Older launcher builds wrote a SHA-256 registry and re-synced changed files
        on every launch. During migration, all paths in that registry are treated
        as already installed. Any other existing local file is also preserved for
        an existing profile, while missing pack files are installed once.
        """
        entries = manifest["files"]
        state_path = self.instance_dir / ".fiercy" / "managed-fiercyzombi.json"
        previous = _load_managed_state(state_path)
        state_document = self._read_state_document(state_path)
        if state_document.get("installation_complete") is True:
            self._emit(100, "Сборка уже установлена · файлы пользовательской копии не изменяются.")
            return {
                "files_total": len(entries), "files_downloaded": 0,
                "files_unchanged": len(entries), "files_preserved": 0,
                "installation_already_complete": True,
                "manifest_stale": bool(stale_manifest), "manifest_warning": stale_warning,
            }

        migrating_existing = self.existing_install or bool(previous)
        to_download: list[dict] = []
        files_preserved = 0
        for entry in entries:
            self._checkpoint(0)
            relative = entry["path"]
            destination = _safe_destination(self.instance_dir, relative)
            if relative in previous:
                files_preserved += 1
                continue
            if migrating_existing and destination.is_file():
                # Do not replace configs/options that may already have been
                # changed by the player before this one-time installer existed.
                files_preserved += 1
                continue
            to_download.append(entry)

        total_bytes = sum(int(item["size"]) for item in to_download)
        progress_lock = threading.Lock()
        progress_state = {"downloaded": 0}
        self._emit(34, f"Первая установка файлов FiercyZombi · {len(to_download)} файлов…")
        downloaded_count = 0
        # A single active file avoids splitting the connection's bandwidth
        # between several mods. Fiercy pack downloads intentionally bypass the
        # launcher's global user cap; pause/cancel remain available.
        for index, entry in enumerate(to_download, 1):
            self._checkpoint(0)
            relative, _actual_hash, _size = self._download_one(
                entry, total_bytes, 0, progress_lock, progress_state
            )
            downloaded_count += 1
            self._emit(
                34 + int(64 * min(total_bytes, progress_state["downloaded"]) / max(total_bytes, 1)),
                f"Установлен файл · {relative} · {index}/{len(to_download)}",
            )

        state_files = {
            item["path"]: {
                "sha256": item["sha256"], "size": item["size"],
                "revision": manifest["source"]["revision"],
            }
            for item in entries
        }
        _atomic_json_write(state_path, {
            "schema_version": 2,
            "pack_id": PACK_ID,
            "pack_version": manifest["pack"]["version"],
            "manifest_revision": manifest["source"]["revision"],
            "installed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "installation_complete": True,
            "installation_mode": "one-time",
            "manifest_stale": bool(stale_manifest),
            "files": state_files,
        })
        for directory in MANAGED_ROOTS:
            (self.instance_dir / directory).mkdir(parents=True, exist_ok=True)
        self._emit(100, "Первая установка FiercyZombi завершена. Файлы больше не синхронизируются автоматически.")
        return {
            "files_total": len(entries),
            "files_downloaded": downloaded_count,
            "files_unchanged": len(entries) - downloaded_count,
            "files_preserved": files_preserved,
            "manifest_stale": bool(stale_manifest),
            "manifest_warning": stale_warning,
            "installation_already_complete": False,
        }

    def run(self) -> None:
        try:
            self._checkpoint(0)
            self._emit(0, "Получение манифеста FiercyZombi с GitHub…")
            cache_path = self.game_root / ".fiercy" / "packs" / PACK_ID / PACK_MANIFEST_NAME
            manifest, stale, warning = fetch_pack_manifest(cache_path, self._session)
            pack = manifest["pack"]
            self._checkpoint(0)
            if self.reset_settings:
                result = self._reset_pack_settings(manifest)
                version_id = ""
            else:
                version_id = self._prepare_runtime(pack)
                self._emit(34, f"Первая установка файлов FiercyZombi · версия {pack['version']}…")
                result = self._install_content_once(manifest, stale, warning)
            result.update({
                "pack": pack,
                "installed_version_id": version_id,
                "loader_version": pack["loader_version"],
                "minecraft_version": pack["minecraft_version"],
                "loader": pack["loader"],
                "manifest_revision": manifest["source"]["revision"],
            })
            self.completed.emit(result)
        except DownloadCancelled:
            log.info("Синхронизация FiercyZombi отменена пользователем.")
            self.cancelled.emit()
        except Exception as exc:
            log.exception("Не удалось установить или проверить FiercyZombi")
            self.failed.emit(str(exc))
        finally:
            self._session.close()
            for session in self._thread_sessions:
                try:
                    session.close()
                except Exception:
                    log.debug("Не удалось закрыть HTTP session FiercyPack", exc_info=True)
