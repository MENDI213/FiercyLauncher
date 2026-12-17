"""FiercyZombi installation, mandatory pre-launch updates and settings restore.

The launcher consumes a manifest generated in MENDI213/FiercyZombi by the
repository's GitHub Actions workflow. Before playing, it requires a fresh online
manifest and reconciles managed official mods/TACZ. Player settings and unowned
files are protected; the explicit reset action restores only pack settings.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import threading
import time
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import urlparse

import requests
from PyQt5.QtCore import QThread, pyqtSignal

from core.download_control import DownloadTaskControl
from core.minecraft_service import _callback, install_neoforge_profile, resolve_java
from core.neoforge_support import find_installed_neoforge_version
from services.update_download import DownloadCancelled
from utils.file_utils import close_file_descriptor, safe_unlink
from core.pack_full_reset import snapshot_full_reset, clear_full_reset_content, restore_full_reset_backup
from config.version import LAUNCHER_NAME, LAUNCHER_VERSION, USER_AGENT
from services.remote_sources import remote_url, allowed_remote_hosts

log = logging.getLogger("fiercy.pack")

from core.pack_update_policy import (
    build_pack_update_plan, build_settings_reset_state, build_legacy_ownership_registry,
    sha256_path, require_fresh_manifest_for_launch,
)

from core.fiercy_pack_manifest import (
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
        # GitHub's raw-content CDN can briefly serve an older `main` manifest
        # immediately after a push. A unique query and no-cache headers force a
        # fresh read; launches must never accept a stale pack revision as current.
        refresh_url = f"{PACK_MANIFEST_URL}?fiercy_refresh={time.time_ns()}"
        response = client.get(
            refresh_url,
            timeout=(8, 25),
            headers={
                "User-Agent": USER_AGENT or f"{LAUNCHER_NAME}/{LAUNCHER_VERSION}",
                "Accept": "application/json",
                "Cache-Control": "no-cache, no-store, max-age=0, must-revalidate",
                "Pragma": "no-cache",
                "Expires": "0",
            },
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
                 existing_install: bool = False, reset_settings: bool = False,
                 full_reset: bool = False, runtime_only: bool = False,
                 require_fresh_manifest: bool = False, parent=None):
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
        self.full_reset = bool(full_reset)
        self.runtime_only = bool(runtime_only)
        self.require_fresh_manifest = bool(require_fresh_manifest)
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

    def _download_entries_concurrently(self, entries: list[dict], total_bytes: int,
                                        progress_lock: threading.Lock,
                                        progress_state: dict) -> list[tuple[str, str, int]]:
        """Download several independent pack files at once, with one shared progress counter."""
        if not entries:
            return []
        worker_count = min(8, len(entries))
        progress_state.setdefault("started", time.monotonic())
        self._emit(-1, f"Загрузка файлов FiercyZombi · одновременно до {worker_count} потоков…")
        results: dict[str, tuple[str, str, int]] = {}
        with ThreadPoolExecutor(max_workers=worker_count, thread_name_prefix="FiercyPack") as pool:
            futures = {
                pool.submit(self._download_one, entry, total_bytes, 0, progress_lock, progress_state): entry
                for entry in entries
            }
            for future in as_completed(futures):
                entry = futures[future]
                self._checkpoint(0)
                result = future.result()
                results[entry["path"]] = result
                self.progress.emit(
                    -1,
                    f"Загружено файлов сборки: {len(results)}/{len(entries)} · "
                    f"активных потоков: {max(0, len(entries) - len(results))}",
                )
        return [results[entry["path"]] for entry in entries]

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
                    allowed_hosts = allowed_remote_hosts() | {
                        "release-assets.githubusercontent.com",
                        "objects.githubusercontent.com",
                    }
                    if final.scheme != "https" or (final.hostname or "").lower() not in allowed_hosts:
                        raise FiercyPackError(f"Источник перенаправил {relative} на недоверенный адрес.")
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
                            with progress_lock:
                                progress_state["downloaded"] += len(chunk)
                                combined = initial_done + progress_state["downloaded"]
                                total = max(1, total_bytes)
                                pct = min(99, int(combined * 100 / total))
                                elapsed = max(time.monotonic() - progress_state.get("started", started), 0.001)
                                current_speed = progress_state["downloaded"] / elapsed / 1048576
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

    def _recover_legacy_managed_state(self, state_document: dict) -> dict:
        """Recover ownership from the exact historical generated manifest.

        The manifest workflow commits its output *after* the source revision,
        so reading fiercy-manifest.json directly at the source revision can
        return an older manifest. Find the manifest commit whose source.revision
        matches the revision recorded by the installed launcher.
        """
        revision = str(state_document.get("manifest_revision") or "").strip().lower()
        if not revision or not re.fullmatch(r"[0-9a-f]{40,64}", revision):
            return {}

        headers = {
            "User-Agent": USER_AGENT or f"{LAUNCHER_NAME}/{LAUNCHER_VERSION}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        historical = None
        try:
            history_response = self._session.get(
                remote_url("fiercyzombi_manifest_history_api", f"https://api.github.com/repos/{PACK_OWNER}/{PACK_REPO}/commits"),
                params={"path": PACK_MANIFEST_NAME, "per_page": 100},
                headers=headers,
                timeout=(8, 25),
            )
            history_response.raise_for_status()
            history = history_response.json()
            if not isinstance(history, list):
                raise ValueError("GitHub вернул некорректную историю манифеста")
            for item in history:
                commit_sha = str(item.get("sha") or "").strip()
                if not re.fullmatch(r"[0-9a-f]{40}", commit_sha, re.IGNORECASE):
                    continue
                manifest_response = self._session.get(
                    f"{PACK_RAW_PREFIX}{commit_sha}/{PACK_MANIFEST_NAME}",
                    headers={**headers, "Accept": "application/json"},
                    timeout=(8, 25),
                )
                if manifest_response.status_code == 404:
                    continue
                manifest_response.raise_for_status()
                candidate = validate_pack_manifest(manifest_response.json())
                if str(candidate["source"]["revision"]).lower() == revision:
                    historical = candidate
                    break
        except (requests.RequestException, ValueError, UnicodeError, FiercyPackError) as exc:
            log.warning("Не удалось найти исторический манифест %s для миграции: %s", revision, exc)
            return {}

        if historical is None:
            log.warning("Исторический манифест FiercyZombi для ревизии %s не найден; файлы не будут удаляться.", revision)
            return {}

        recovered = {}
        for entry in historical["files"]:
            relative = entry["path"]
            destination = _safe_destination(self.instance_dir, relative)
            if (not destination.is_file() and relative.startswith("mods/")
                    and relative.lower().endswith(".jar")):
                disabled_destination = _safe_destination(self.instance_dir, relative + ".disabled")
                if disabled_destination.is_file() and not disabled_destination.is_symlink():
                    destination = disabled_destination
            if not destination.is_file() or destination.is_symlink():
                continue
            try:
                local_hash = sha256_path(destination)
            except OSError:
                continue
            if local_hash == str(entry["sha256"]).lower():
                recovered[relative] = {
                    "sha256": local_hash,
                    "size": int(entry["size"]),
                    "revision": revision,
                }
        log.info("Восстановлено %s записей владения из исторического манифеста %s",
                 len(recovered), revision)
        return recovered

    @staticmethod
    def _read_validated_manifest_cache(cache_path: Path) -> dict | None:
        """Read the cached manifest before fetch_pack_manifest replaces it."""
        try:
            payload = json.loads(cache_path.read_text(encoding="utf-8"))
            return validate_pack_manifest(payload)
        except (OSError, UnicodeError, json.JSONDecodeError, ValueError, FiercyPackError):
            return None

    def _resolve_previous_manifest(
        self, state_path: Path, current_manifest: dict, cached_manifest: dict | None
    ) -> dict | None:
        """Find the exact previous manifest revision recorded by a legacy install.

        If the one-file cache has already been overwritten with the current
        manifest, locate the generated-manifest commit whose parent is the old
        source revision. This recovers the old SHA baseline without guessing.
        """
        state = self._read_state_document(state_path)
        old_revision = str(state.get("manifest_revision", "")).strip().lower()
        if not old_revision:
            return None
        retry_after = int(state.get("previous_manifest_retry_after", 0) or 0)
        if retry_after > int(time.time()):
            log.debug(
                "Пропускаем повторный запрос истории FiercyZombi до %s: предыдущая попытка упёрлась в лимит/сеть.",
                time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(retry_after)),
            )
            return None

        for candidate in (cached_manifest, current_manifest):
            if (isinstance(candidate, dict)
                    and str(candidate.get("source", {}).get("revision", "")).lower() == old_revision):
                return candidate

        if len(old_revision) != 40 or any(ch not in "0123456789abcdef" for ch in old_revision):
            log.warning("Не удалось мигрировать старую FiercyZombi: локальная ревизия манифеста некорректна.")
            return None

        api_url = remote_url("fiercyzombi_manifest_history_api", f"https://api.github.com/repos/{PACK_OWNER}/{PACK_REPO}/commits")
        headers = {
            "User-Agent": USER_AGENT or f"{LAUNCHER_NAME}/{LAUNCHER_VERSION}",
            "Accept": "application/vnd.github+json",
            "Cache-Control": "no-cache",
        }
        try:
            response = self._session.get(
                api_url, params={"path": PACK_MANIFEST_NAME, "per_page": 100},
                timeout=(8, 20), headers=headers,
            )
            response.raise_for_status()
            commits = response.json()
            if not isinstance(commits, list):
                return None
            for commit in commits:
                if not isinstance(commit, dict):
                    continue
                parents = commit.get("parents", [])
                if not any(str(parent.get("sha", "")).lower() == old_revision
                           for parent in parents if isinstance(parent, dict)):
                    continue
                commit_sha = str(commit.get("sha", "")).strip().lower()
                if len(commit_sha) != 40 or any(ch not in "0123456789abcdef" for ch in commit_sha):
                    continue
                old_url = f"{PACK_RAW_PREFIX}{commit_sha}/{PACK_MANIFEST_NAME}"
                old_response = self._session.get(old_url, timeout=(8, 25), headers={
                    **headers, "Accept": "application/json",
                })
                old_response.raise_for_status()
                old_manifest = validate_pack_manifest(old_response.json())
                if str(old_manifest["source"]["revision"]).lower() == old_revision:
                    log.info("Восстановлен предыдущий манифест FiercyZombi: %s", old_revision)
                    return old_manifest
        except (requests.RequestException, ValueError, UnicodeError, FiercyPackError) as exc:
            log.warning("Не удалось восстановить предыдущий манифест FiercyZombi (%s): %s", old_revision, exc)
            retry_at = int(time.time()) + 900
            response = getattr(exc, "response", None)
            try:
                reset_at = int((getattr(response, "headers", {}) or {}).get("X-RateLimit-Reset", 0) or 0)
                retry_at = max(retry_at, reset_at)
            except (TypeError, ValueError):
                pass
            state["previous_manifest_retry_after"] = retry_at
            try:
                _atomic_json_write(state_path, state)
            except (OSError, TypeError, ValueError):
                log.debug("Не удалось сохранить задержку исторического запроса FiercyZombi", exc_info=True)
        log.warning(
            "Предыдущий манифест FiercyZombi для ревизии %s не найден; неизвестные локальные файлы будут сохранены.",
            old_revision,
        )
        return None

    def _recover_historical_removed_files(self, current_manifest: dict, max_manifests: int = 100) -> dict | None:
        """Recover ownership of orphaned local mods from older published manifests.

        This is a safety net for installations whose local ownership registry was
        incomplete or whose manifest_revision was already advanced by an older
        launcher build. Only exact SHA-256 matches of files previously published
        by this pack are adopted; unrelated/edited user files are never deleted.
        Returns None when GitHub history could not be checked.
        """
        current_paths = {
            str(item.get("path", ""))
            for item in current_manifest.get("files", [])
            if isinstance(item, dict)
        }
        current_revision = str(current_manifest.get("source", {}).get("revision", "")).lower()
        headers = {
            "User-Agent": USER_AGENT or f"{LAUNCHER_NAME}/{LAUNCHER_VERSION}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "Cache-Control": "no-cache",
        }
        recovered: dict[str, dict] = {}
        local_hashes: dict[str, str] = {}
        try:
            response = self._session.get(
                remote_url("fiercyzombi_manifest_history_api", f"https://api.github.com/repos/{PACK_OWNER}/{PACK_REPO}/commits"),
                params={"path": PACK_MANIFEST_NAME, "per_page": 100},
                headers=headers,
                timeout=(8, 25),
            )
            response.raise_for_status()
            history = response.json()
            if not isinstance(history, list):
                raise ValueError("GitHub вернул некорректную историю манифеста")

            inspected = 0
            for item in history:
                if inspected >= max(1, min(int(max_manifests), 100)):
                    break
                commit_sha = str(item.get("sha") or "").strip()
                if not re.fullmatch(r"[0-9a-f]{40}", commit_sha, re.IGNORECASE):
                    continue
                inspected += 1
                manifest_response = self._session.get(
                    f"{PACK_RAW_PREFIX}{commit_sha}/{PACK_MANIFEST_NAME}",
                    headers={**headers, "Accept": "application/json"},
                    timeout=(8, 25),
                )
                if manifest_response.status_code == 404:
                    continue
                manifest_response.raise_for_status()
                historical = validate_pack_manifest(manifest_response.json())
                if str(historical.get("source", {}).get("revision", "")).lower() == current_revision:
                    continue

                for entry in historical.get("files", []):
                    relative = str(entry.get("path", ""))
                    # Normal sync policy intentionally leaves player settings,
                    # resource packs and shaders alone. Historical cleanup is
                    # limited to official mod binaries and TACZ payloads.
                    is_mod = relative.startswith("mods/") and relative.lower().endswith(".jar")
                    is_tacz = relative.startswith("tacz/")
                    if (not (is_mod or is_tacz) or relative in current_paths
                            or relative in recovered):
                        continue
                    destination = _safe_destination(self.instance_dir, relative)
                    if not destination.is_file() or destination.is_symlink():
                        continue
                    actual = local_hashes.get(relative)
                    if actual is None:
                        actual = sha256_path(destination)
                        local_hashes[relative] = actual
                    expected = str(entry.get("sha256") or "").lower()
                    if actual == expected:
                        recovered[relative] = {
                            "sha256": actual,
                            "size": int(entry["size"]),
                            "revision": str(historical["source"]["revision"]),
                        }
            log.info(
                "Историческая проверка FiercyZombi: найдено %d удалённых официальных файлов "
                "по точному SHA-256 (проверено манифестов: %d).",
                len(recovered), inspected,
            )
            return recovered
        except (requests.RequestException, ValueError, UnicodeError, OSError, FiercyPackError) as exc:
            log.warning("Не удалось проверить историю манифестов FiercyZombi для очистки старых модов: %s", exc)
            return None

    @staticmethod
    def _is_settings_file(relative: str) -> bool:
        return is_settings_pack_path(relative)

    def _backup_pack_file(self, relative: str, backup_stamp: str) -> Path | None:
        """Keep a recoverable copy before replacing or removing official files."""
        source = _safe_destination(self.instance_dir, relative)
        if not source.is_file() or source.is_symlink():
            return None
        backup_root = self.instance_dir / ".fiercy" / "backups" / "pack-updates" / backup_stamp
        backup = _safe_destination(backup_root, relative)
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, backup)
        return backup

    @staticmethod
    def _backup_stamp() -> str:
        return time.strftime("%Y%m%d-%H%M%S", time.gmtime()) + f"-{time.time_ns() % 1_000_000_000:09d}"

    def _reset_pack_settings(self, manifest: dict) -> dict:
        """Explicitly restore tracked settings and remove obsolete tracked settings."""
        entries = manifest["files"]
        state_path = self.instance_dir / ".fiercy" / "managed-fiercyzombi.json"
        settings_entries = [item for item in entries if self._is_settings_file(item["path"])]
        if not settings_entries:
            raise FiercyPackError(
                "В манифесте FiercyZombi пока нет файлов настроек. Добавь config/, "
                "defaultconfigs/, kubejs/ и/или options.txt в репозиторий и пересобери манифест."
            )

        state_document = self._read_state_document(state_path)
        previous_files = state_document.get("files", {}) if isinstance(state_document, dict) else {}
        if not isinstance(previous_files, dict):
            previous_files = {}
        current_settings = {item["path"]: item for item in settings_entries}
        obsolete = [
            relative for relative in previous_files
            if self._is_settings_file(str(relative)) and str(relative) not in current_settings
        ]
        total_bytes = sum(int(item["size"]) for item in settings_entries)
        progress_lock = threading.Lock()
        progress_state = {"downloaded": 0}
        backup_stamp = self._backup_stamp()
        self._emit(34, f"Сброс настроек FiercyZombi · {len(settings_entries)} файлов…")
        downloaded_count = 0
        progress_state["started"] = time.monotonic()

        # Backup all currently tracked or repository-owned settings before any
        # replacement. Untracked files created by the player are not touched.
        for entry in settings_entries:
            self._checkpoint(0)
            destination = _safe_destination(self.instance_dir, entry["path"])
            if destination.is_file():
                self._backup_pack_file(entry["path"], backup_stamp)

        reset_results = self._download_entries_concurrently(
            settings_entries, total_bytes, progress_lock, progress_state
        )
        downloaded_count = len(reset_results)
        self._emit(
            90,
            f"Настройки восстановлены · {downloaded_count}/{len(settings_entries)} файлов",
        )

        removed_count = 0
        for relative in obsolete:
            self._checkpoint(0)
            destination = _safe_destination(self.instance_dir, relative)
            if destination.is_file() and not destination.is_symlink():
                self._backup_pack_file(relative, backup_stamp)
                destination.unlink()
                removed_count += 1

        state_files = dict(previous_files)
        for relative in obsolete:
            state_files.pop(relative, None)
        for entry in settings_entries:
            state_files[entry["path"]] = {
                "sha256": entry["sha256"],
                "size": int(entry["size"]),
                "revision": manifest["source"]["revision"],
            }
        # Keep the global manifest revision unchanged. A settings-only reset
        # must not mark the mods/TACZ portion of a newer pack revision installed.
        state_document = build_settings_reset_state(
            state_document,
            state_files,
            manifest["source"]["revision"],
            time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        )
        state_document["pack_id"] = PACK_ID
        state_document["installation_complete"] = bool(
            state_document.get("installation_complete", True)
        )
        state_path.parent.mkdir(parents=True, exist_ok=True)
        _atomic_json_write(state_path, state_document)
        self._emit(100, "Настройки FiercyZombi восстановлены из GitHub. Резервные копии сохранены.")
        return {
            "settings_reset": True,
            "settings_files_reset": len(settings_entries),
            "files_downloaded": downloaded_count,
            "files_removed": removed_count,
            "backup_directory": str(self.instance_dir / ".fiercy" / "backups" / "pack-updates" / backup_stamp),
        }

    def _snapshot_full_reset(self, backup_stamp: str) -> Path:
        return snapshot_full_reset(self.instance_dir, backup_stamp)

    def _clear_full_reset_content(self) -> None:
        clear_full_reset_content(self.instance_dir)

    def _restore_full_reset_backup(self, backup_root: Path) -> None:
        restore_full_reset_backup(self.instance_dir, backup_root)

    def _full_reset_pack(self, manifest: dict) -> dict:
        """Back up, wipe and re-download every managed pack file as one operation."""
        entries = manifest["files"]
        state_path = self.instance_dir / ".fiercy" / "managed-fiercyzombi.json"
        state_document = self._read_state_document(state_path)
        backup_stamp = self._backup_stamp()
        backup_root = self._snapshot_full_reset(backup_stamp)
        total_bytes = sum(int(item["size"]) for item in entries)
        progress_lock = threading.Lock()
        progress_state = {"downloaded": 0}
        downloaded_count = 0

        try:
            self._emit(8, "Резервная копия создана. Очищаем файлы FiercyZombi…")
            self._clear_full_reset_content()
            for index, entry in enumerate(entries, 1):
                self._checkpoint(0)
                self._download_one(entry, total_bytes, 0, progress_lock, progress_state)
                downloaded_count += 1
                percent = 12 + int(84 * min(total_bytes, progress_state["downloaded"]) / max(total_bytes, 1))
                self._emit(
                    min(98, percent),
                    f"Полный сброс · загружено {entry['path']} · {index}/{len(entries)}",
                )

            revision = str(manifest["source"]["revision"])
            next_files = {
                item["path"]: {
                    "sha256": str(item["sha256"]),
                    "size": int(item["size"]),
                    "revision": revision,
                }
                for item in entries
            }
            state_path.parent.mkdir(parents=True, exist_ok=True)
            _atomic_json_write(state_path, {
                "schema_version": 3,
                "pack_id": PACK_ID,
                "pack_version": manifest["pack"]["version"],
                "manifest_revision": revision,
                "installed_at": state_document.get("installed_at") or time.strftime(
                    "%Y-%m-%dT%H:%M:%SZ", time.gmtime()
                ),
                "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "installation_complete": True,
                "installation_mode": "full-reset",
                "manifest_stale": False,
                "files": next_files,
            })
        except DownloadCancelled:
            log.info("Полный сброс FiercyZombi отменён; восстанавливаем исходные файлы.")
            try:
                self._restore_full_reset_backup(backup_root)
            except Exception as restore_error:
                raise FiercyPackError(
                    "Сброс отменён, но автоматический откат завершился ошибкой. "
                    f"Резервная копия сохранена здесь: {backup_root}. Ошибка отката: {restore_error}"
                ) from restore_error
            raise
        except Exception as reset_error:
            log.exception("Полный сброс FiercyZombi не завершился; восстанавливаем резервную копию")
            try:
                self._restore_full_reset_backup(backup_root)
            except Exception as restore_error:
                raise FiercyPackError(
                    "Полный сброс FiercyZombi прерван, и автоматический откат тоже завершился ошибкой. "
                    f"Резервная копия сохранена здесь: {backup_root}. "
                    f"Ошибка сброса: {reset_error}. Ошибка отката: {restore_error}"
                ) from reset_error
            raise FiercyPackError(
                "Полный сброс не завершён. Исходные файлы автоматически восстановлены из резервной копии. "
                f"Копия сохранена: {backup_root}. Причина: {reset_error}"
            ) from reset_error

        self._emit(100, f"Полный сброс FiercyZombi завершён · восстановлено файлов: {downloaded_count}.")
        return {
            "full_reset": True,
            "files_total": len(entries),
            "files_downloaded": downloaded_count,
            "files_updated": 0,
            "files_removed": 0,
            "files_preserved": 0,
            "installation_already_complete": False,
            "manifest_stale": False,
            "backup_directory": str(backup_root),
        }

    def _install_content_once(
        self, manifest: dict, stale_manifest: bool, stale_warning: str,
        previous_manifest: dict | None = None,
    ) -> dict:
        """Install initially, then safely reconcile official changes before launches/checks.

        Ordinary game launches never call this method. Existing tracked binaries are
        upgraded/removed only when their local SHA-256 still matches the previously
        installed official version. Player edits, untracked additions and settings
        are kept. All replaced/deleted official files are backed up first.
        """
        entries = manifest["files"]
        state_path = self.instance_dir / ".fiercy" / "managed-fiercyzombi.json"
        previous = _load_managed_state(state_path)
        state_document = self._read_state_document(state_path)
        revision = str(manifest["source"]["revision"])
        previous_revision = str(state_document.get("manifest_revision", "")).strip()
        same_revision = bool(
            state_document.get("installation_complete") is True
            and previous_revision == revision
        )

        # Older launcher builds recorded the installed manifest revision but did
        # not keep per-file SHA ownership. Recover only files that still exactly
        # match the SHA values from that previous manifest. This lets official
        # mods/TACZ update or disappear while edited/user-added files stay intact.
        legacy_adopted = 0
        if self.existing_install and previous_manifest:
            inferred = build_legacy_ownership_registry(previous_manifest, self.instance_dir)
            for relative, record in inferred.items():
                if relative not in previous:
                    previous[relative] = record
                    legacy_adopted += 1
            if legacy_adopted:
                log.info(
                    "Миграция FiercyZombi: восстановлено владение %d файлами по SHA-256 старой ревизии %s.",
                    legacy_adopted, previous_revision or previous_manifest.get("source", {}).get("revision", "?"),
                )

        # Recover an officially published JAR that has become untracked because
        # an older launcher advanced manifest_revision before recording its SHA.
        # This is intentionally hash-based and limited to mods/ and tacz/ payloads.
        history_scan_done = False
        if self.existing_install and state_document.get("historical_recovery_revision") != revision:
            current_paths = {str(item.get("path", "")) for item in entries}
            has_untracked_pack_binary = False
            # Mods are now reconciled authoritatively by the current manifest;
            # historical ownership recovery is needed only for legacy TACZ files.
            folder = self.instance_dir / "tacz"
            if folder.is_dir() and not folder.is_symlink():
                for candidate in folder.rglob("*"):
                    if not candidate.is_file() or candidate.is_symlink():
                        continue
                    relative = candidate.relative_to(self.instance_dir).as_posix()
                    if relative not in current_paths and relative not in previous:
                        has_untracked_pack_binary = True
                        break
            if has_untracked_pack_binary:
                retry_after = int(state_document.get("historical_recovery_retry_after", 0) or 0)
                if retry_after > int(time.time()):
                    log.info(
                        "Историческая проверка TACZ отложена до %s; неизвестные файлы сохранены.",
                        time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(retry_after)),
                    )
                else:
                    historical_files = self._recover_historical_removed_files(manifest)
                    if historical_files is None:
                        retry_at = int(time.time()) + 900
                        state_document["historical_recovery_retry_after"] = retry_at
                        log.warning(
                            "История GitHub временно недоступна. Продолжаем сверку текущего манифеста; "
                            "неизвестные TACZ-файлы оставлены на месте, повтор через 15 минут."
                        )
                    else:
                        for relative, record in historical_files.items():
                            if relative not in previous:
                                previous[relative] = record
                                legacy_adopted += 1
                        state_document["historical_recovery_revision"] = revision
                        state_document["historical_recovery_retry_after"] = 0
                        history_scan_done = True

        migrating_existing = self.existing_install or bool(previous)
        plan = build_pack_update_plan(entries, previous, self.instance_dir)

        # Final authoritative sweep at the worker boundary. This also covers
        # legacy installs whose ownership state was empty or malformed.
        manifest_mod_paths = {
            str(item.get("path", "")).casefold()
            for item in entries
            if str(item.get("path", "")).casefold().startswith("mods/")
            and str(item.get("path", "")).casefold().endswith(".jar")
        }
        mods_root = self.instance_dir / "mods"
        if mods_root.is_dir() and not mods_root.is_symlink():
            for candidate in mods_root.rglob("*"):
                if not candidate.is_file() or candidate.is_symlink():
                    continue
                relative = candidate.relative_to(self.instance_dir).as_posix()
                lowered = relative.casefold()
                if not (lowered.endswith(".jar") or lowered.endswith(".jar.disabled")):
                    continue
                canonical = relative[:-9] if lowered.endswith(".jar.disabled") else relative
                if canonical.casefold() in manifest_mod_paths:
                    if lowered.endswith(".jar.disabled"):
                        previous[relative] = {"sha256": sha256_path(candidate)}
                        if relative not in plan["removals"]:
                            plan["removals"].append(relative)
                    continue
                previous[relative] = {"sha256": sha256_path(candidate)}
                if relative not in plan["removals"]:
                    plan["removals"].append(relative)
                plan["next_files"].pop(relative, None)

        # During migration from builds that predate the ownership registry, keep
        # every existing file. Only missing official files are installed and
        # recorded. This avoids claiming the player's pre-existing custom mods.
        # The update plan now already handles legacy profiles: mods are
        # reconciled against GitHub, while untracked settings and resource packs
        # remain protected by build_pack_update_plan.


        downloads = list(plan["downloads"])
        updates = list(plan["updates"])
        removals = list(plan["removals"])
        next_files = dict(plan["next_files"])
        total_downloads = downloads + updates
        total_bytes = sum(int(item["size"]) for item in total_downloads)
        log.info(
            "FiercyZombi update plan: local_revision=%s remote_revision=%s downloads=%d updates=%d removals=%d preserved=%d legacy_adopted=%d",
            previous_revision or "unknown", revision, len(downloads), len(updates), len(removals),
            len(set(plan["preserved"])), legacy_adopted,
        )
        progress_lock = threading.Lock()
        progress_state = {"downloaded": 0}
        backup_stamp = self._backup_stamp()

        if state_document.get("installation_complete") is True:
            self._emit(34, f"Проверка обновления FiercyZombi · новые/изменённые {len(total_downloads)} · удаление {len(removals)}…")
        else:
            self._emit(34, f"Первая установка файлов FiercyZombi · {len(total_downloads)} файлов…")

        # Back up changed official files before writing replacements. The
        # download itself is atomic (.part -> os.replace), so a failed network
        # request leaves the original file untouched.
        for entry in updates:
            self._checkpoint(0)
            relative = entry["path"]
            backup_relative = relative + ".disabled" if entry.get("_fiercy_disabled") else relative
            destination = _safe_destination(self.instance_dir, backup_relative)
            if destination.is_file() and not destination.is_symlink():
                self._backup_pack_file(backup_relative, backup_stamp)

        downloaded_count = 0
        updated_count = 0
        progress_state["started"] = time.monotonic()
        downloaded_results = self._download_entries_concurrently(
            total_downloads, total_bytes, progress_lock, progress_state
        )
        for entry, (relative, _actual_hash, _size) in zip(total_downloads, downloaded_results):
            self._checkpoint(0)
            if entry.get("_fiercy_disabled"):
                active_path = _safe_destination(self.instance_dir, relative)
                disabled_path = _safe_destination(self.instance_dir, relative + ".disabled")
                if active_path.is_file() and not active_path.is_symlink():
                    # Keep the mod disabled after replacing its binary.
                    os.replace(active_path, disabled_path)
            downloaded_count += 1
            if entry in updates:
                updated_count += 1
            next_files[relative] = {
                "sha256": entry["sha256"],
                "size": int(entry["size"]),
                "revision": revision,
            }
            self._emit(
                34 + int(52 * min(total_bytes, progress_state["downloaded"]) / max(total_bytes, 1)),
                f"Файл сборки получен · {relative} · {downloaded_count}/{len(total_downloads)}",
            )

        removed_count = 0
        for relative in removals:
            self._checkpoint(0)
            destination = _safe_destination(self.instance_dir, relative)
            if not destination.is_file() or destination.is_symlink():
                continue
            old_record = previous.get(relative, {})
            try:
                local_sha = sha256_path(destination)
            except OSError:
                continue
            if local_sha != str(old_record.get("sha256") or "").lower():
                # The file changed after planning (e.g. the game or an editor
                # was still open); keep it rather than deleting user data.
                next_files.pop(relative, None)
                plan["preserved"].append(relative)
                continue
            self._backup_pack_file(relative, backup_stamp)
            destination.unlink()
            removed_count += 1
            next_files.pop(relative, None)

        # Stamp all newly managed official files with the exact manifest
        # revision. Preserve older SHA records for locally modified files.
        manifest_paths = {str(item.get("path", "")) for item in entries}
        for relative, record in list(next_files.items()):
            record = dict(record)
            if relative in manifest_paths and relative not in plan["preserved"]:
                record["revision"] = revision
            next_files[relative] = record

        state_path.parent.mkdir(parents=True, exist_ok=True)
        _atomic_json_write(state_path, {
            "schema_version": 3,
            "pack_id": PACK_ID,
            "pack_version": manifest["pack"]["version"],
            "manifest_revision": revision,
            "installed_at": state_document.get("installed_at") or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "installation_complete": True,
            "installation_mode": "managed-updates",
            "manifest_stale": bool(stale_manifest),
            "historical_recovery_revision": (
                revision if history_scan_done
                else str(state_document.get("historical_recovery_revision") or "")
            ),
            "historical_recovery_retry_after": int(state_document.get("historical_recovery_retry_after", 0) or 0),
            "previous_manifest_retry_after": int(state_document.get("previous_manifest_retry_after", 0) or 0),
            "files": next_files,
        })
        for directory in MANAGED_ROOTS:
            (self.instance_dir / directory).mkdir(parents=True, exist_ok=True)
        no_content_changes = not total_downloads and not removed_count
        if same_revision and no_content_changes:
            message = (
                "FiercyZombi проверена: изменений нет · "
                f"сохранено пользовательских файлов {len(set(plan['preserved']))}."
            )
        else:
            message = (
                f"FiercyZombi обновлена · скачано {len(downloads)} · заменено {updated_count} · "
                f"удалено {removed_count} · сохранено пользовательских файлов {len(set(plan['preserved']))}."
            )
        self._emit(100, message)
        return {
            "files_total": len(entries),
            "files_downloaded": downloaded_count,
            "files_updated": updated_count,
            "files_removed": removed_count,
            "files_unchanged": len(plan["unchanged"]),
            "files_preserved": len(set(plan["preserved"])),
            "installation_already_complete": bool(same_revision and no_content_changes),
            "legacy_files_adopted": legacy_adopted,
            "manifest_stale": bool(stale_manifest),
            "manifest_warning": stale_warning,
            "backup_directory": (str(self.instance_dir / ".fiercy" / "backups" / "pack-updates" / backup_stamp)
                                 if updates or removals else ""),
        }

    def run(self) -> None:
        try:
            self._checkpoint(0)
            if self.runtime_only:
                # A repair triggered by the Play button must not poll GitHub or
                # reconcile modpack files. It prepares only the pinned Minecraft /
                # NeoForge runtime; official pack updates stay behind the explicit
                # "Проверить обновления сборки" action.
                pack = {
                    "minecraft_version": PACK_DEFAULT_MINECRAFT,
                    "loader": PACK_DEFAULT_LOADER,
                    "loader_version": PACK_DEFAULT_LOADER_VERSION,
                    "version": "runtime-repair",
                }
                self._emit(0, "Восстановление только Minecraft / NeoForge…")
                version_id = self._prepare_runtime(pack)
                result = {
                    "runtime_repaired_only": True,
                    "files_downloaded": 0,
                    "files_updated": 0,
                    "files_removed": 0,
                    "files_preserved": 0,
                    "installation_already_complete": True,
                }
                manifest_revision = ""
            else:
                self._emit(0, "Получение манифеста FiercyZombi с GitHub…")
                cache_path = self.game_root / ".fiercy" / "packs" / PACK_ID / PACK_MANIFEST_NAME
                state_path = self.instance_dir / ".fiercy" / "managed-fiercyzombi.json"
                cached_manifest = self._read_validated_manifest_cache(cache_path)
                manifest, stale, warning = fetch_pack_manifest(cache_path, self._session)
                # A cached manifest cannot prove that the local mod list is
                # current. Every pack operation must have verified the live
                # GitHub manifest; never silently reconcile against stale data.
                require_fresh_manifest_for_launch(stale, warning)
                log.info(
                    "Получен манифест FiercyZombi: revision=%s generated_at=%s files=%d stale=%s",
                    manifest["source"]["revision"], manifest.get("generated_at", ""),
                    len(manifest["files"]), stale,
                )
                previous_manifest = (
                    self._resolve_previous_manifest(state_path, manifest, cached_manifest)
                    if self.existing_install and not self.reset_settings and not self.full_reset else None
                )
                pack = manifest["pack"]
                self._checkpoint(0)
                if self.full_reset:
                    version_id = f"{pack['loader']}-{pack['loader_version']}"
                    result = self._full_reset_pack(manifest)
                elif self.reset_settings:
                    result = self._reset_pack_settings(manifest)
                    version_id = ""
                else:
                    version_id = self._prepare_runtime(pack)
                    self._emit(34, f"Первая установка файлов FiercyZombi · версия {pack['version']}…")
                    result = self._install_content_once(
                        manifest, stale, warning, previous_manifest=previous_manifest
                    )
                result.update({
                    "manifest_stale": bool(stale),
                    "manifest_warning": warning,
                })
                manifest_revision = manifest["source"]["revision"]

            result.update({
                "pack": pack,
                "installed_version_id": version_id,
                "loader_version": pack["loader_version"],
                "minecraft_version": pack["minecraft_version"],
                "loader": pack["loader"],
                "manifest_revision": manifest_revision,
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
