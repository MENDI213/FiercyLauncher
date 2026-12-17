"""Fast, verified downloads for launcher release assets.

GitHub release assets are downloaded using parallel HTTP Range requests when the
CDN supports them, with a safe sequential fallback for proxies/CDNs that do not.
"""
from __future__ import annotations

import hashlib
import logging
import math
import os
import re
import shutil
import tempfile
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit, urljoin

import requests
from services.remote_sources import allowed_remote_hosts

log = logging.getLogger("fiercy.update_download")
USER_AGENT = "FiercyLauncher-Updater/1.0"
ProgressCallback = Callable[[int, int, float, str], None]


class DownloadCancelled(Exception):
    """Raised when the user cancels a release download."""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest().lower()


class _SpeedTracker:
    """Estimate current throughput from a rolling window, not lifetime average."""

    def __init__(self, started: float, window_seconds: float = 3.0) -> None:
        self.window_seconds = max(1.0, float(window_seconds))
        self.samples = deque([(started, 0)])
        self.last_done = 0
        self._lock = threading.Lock()

    def update(self, done: int) -> float:
        # Several range workers report progress concurrently. Keep the rolling
        # window coherent even if callbacks arrive almost simultaneously.
        with self._lock:
            now = time.monotonic()
            done = max(0, int(done))
            # A retry can restart a range/file. Reset the sample window so a retry
            # does not produce a negative or misleading speed value.
            if done < self.last_done:
                self.samples.clear()
                self.samples.append((now, done))
                self.last_done = done
                return 0.0
            self.last_done = done
            self.samples.append((now, done))
            while len(self.samples) > 1 and now - self.samples[0][0] > self.window_seconds:
                self.samples.popleft()
            first_time, first_done = self.samples[0]
            elapsed = max(0.001, now - first_time)
            return max(0.0, (done - first_done) / elapsed)


def _notify(callback: ProgressCallback | None, done: int, total: int,
            started: float, label: str = "Загрузка обновления",
            speed_tracker: _SpeedTracker | None = None,
            speed_bytes: int | None = None) -> None:
    if callback is None:
        return
    elapsed = max(0.001, time.monotonic() - started)
    speed = speed_tracker.update(done if speed_bytes is None else speed_bytes) if speed_tracker is not None else done / elapsed
    try:
        callback(done, total, speed, label)
    except Exception:
        log.debug("Update progress callback failed", exc_info=True)


def _allowed_github_host(host: str | None) -> bool:
    host = (host or "").lower().rstrip(".")
    return host in {"github.com", "api.github.com"} or host in allowed_remote_hosts() or host.endswith(".githubusercontent.com")


def _check_url(url: str) -> None:
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or not _allowed_github_host(parsed.hostname)
            or parsed.username or parsed.password):
        raise ValueError("Ссылка обновления должна вести на GitHub или доверенный HTTPS-хост из конфигурации источников.")


def _safe_get(url: str, session=None, **kwargs):
    """Follow only HTTPS redirects to GitHub-owned download hosts.

    A persistent Session may be supplied by a range worker so its TCP/TLS
    connection can be reused for several consecutive chunks.
    """
    current = url
    client = session if session is not None else requests
    for _ in range(6):
        _check_url(current)
        response = client.get(current, allow_redirects=False, **kwargs)
        if response.status_code not in {301, 302, 303, 307, 308}:
            return response
        location = response.headers.get("Location")
        close = getattr(response, "close", None)
        if callable(close):
            close()
        if not location:
            raise ValueError("GitHub вернул перенаправление без адреса.")
        current = urljoin(current, location)
    raise ValueError("Слишком много перенаправлений при загрузке обновления.")


def _probe_ranges(url: str, timeout: tuple[int, int]) -> tuple[bool, int]:
    headers = {
        "User-Agent": USER_AGENT,
        "Accept-Encoding": "identity",
        "Range": "bytes=0-0",
    }
    with _safe_get(url, headers=headers, timeout=timeout, stream=True) as response:
        _check_url(response.url)
        if response.status_code != 206:
            return False, int(response.headers.get("Content-Length", 0) or 0)
        match = re.fullmatch(r"bytes\s+0-0/(\d+)", response.headers.get("Content-Range", "").strip(), re.I)
        if not match:
            return False, 0
        return True, int(match.group(1))


def _download_single(url: str, temporary: Path, expected_size: int,
                     callback: ProgressCallback | None, cancel_event: threading.Event | None,
                     started: float, timeout: tuple[int, int], download_control=None,
                     rate_limiter=None, speed_tracker: _SpeedTracker | None = None) -> int:
    last_error: Exception | None = None
    for attempt in range(1, 4):
        temporary.unlink(missing_ok=True)
        done = 0
        try:
            headers = {"User-Agent": USER_AGENT, "Accept-Encoding": "identity"}
            with _safe_get(url, stream=True, timeout=timeout, headers=headers) as response:
                response.raise_for_status()
                _check_url(response.url)
                response_size = int(response.headers.get("Content-Length", 0) or 0)
                total = expected_size or response_size
                with temporary.open("wb") as output:
                    for chunk in response.iter_content(chunk_size=1024 * 1024):
                        if cancel_event is not None and cancel_event.is_set():
                            raise DownloadCancelled()
                        if not chunk:
                            continue
                        if download_control is not None:
                            download_control.checkpoint(len(chunk), rate_limiter)
                        output.write(chunk)
                        done += len(chunk)
                        _notify(callback, done, total, started,
                                f"GitHub · 1 поток: {done / 1048576:.1f} / {total / 1048576:.1f} МБ" if total else
                                f"GitHub · 1 поток: {done / 1048576:.1f} МБ", speed_tracker)
                if total and done != total:
                    raise IOError(f"Сервер передал {done} байт вместо {total} байт.")
                return done
        except DownloadCancelled:
            temporary.unlink(missing_ok=True)
            raise
        except Exception as exc:
            last_error = exc
            temporary.unlink(missing_ok=True)
            if attempt < 3:
                time.sleep(0.7 * attempt)
    raise RuntimeError(f"Не удалось скачать архив после 3 попыток: {last_error}") from last_error


def download_verified_asset(
    url: str,
    expected_sha256: str,
    target: Path | str,
    expected_size: int = 0,
    progress: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
    max_workers: int = 24,
    download_control=None,
    rate_limiter=None,
) -> Path:
    """Download an HTTPS GitHub release asset quickly and verify SHA-256.

    Parallel ranges are used only when the CDN explicitly responds with HTTP 206
    and a valid Content-Range header. Otherwise a retried single-stream download
    is used. The destination is atomically replaced only after hash validation.
    """
    _check_url(str(url))
    expected_sha256 = str(expected_sha256).lower().strip()
    if not re.fullmatch(r"[0-9a-f]{64}", expected_sha256):
        raise ValueError("Неверная контрольная сумма SHA-256.")

    destination = Path(target)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.is_file() and sha256_file(destination) == expected_sha256:
        sidecar = destination.with_name(destination.name + ".sha256")
        sidecar_tmp = sidecar.with_suffix(sidecar.suffix + ".new")
        sidecar_tmp.write_text(expected_sha256 + "\n", encoding="ascii")
        os.replace(sidecar_tmp, sidecar)
        size = destination.stat().st_size
        _notify(progress, size, size, time.monotonic(), f"Проверенный кеш: {destination.name}")
        return destination
    destination.unlink(missing_ok=True)

    started = time.monotonic()
    speed_tracker = _SpeedTracker(started)
    temporary = destination.with_name(destination.name + ".download")
    temporary.unlink(missing_ok=True)
    timeout = (15, 90)
    work_dir = Path(tempfile.mkdtemp(prefix="fiercy-ranges-", dir=str(destination.parent)))
    try:
        if cancel_event is not None and cancel_event.is_set():
            raise DownloadCancelled()

        try:
            ranges_supported, discovered_size = _probe_ranges(str(url), timeout)
        except Exception as exc:
            log.info("Range probe failed; using a normal download: %s", exc)
            ranges_supported, discovered_size = False, 0
        total = int(expected_size or discovered_size or 0)
        used_parallel = False

        if ranges_supported and total >= 4 * 1024 * 1024:
            # Dynamic work queue: each worker reuses its own HTTP session and
            # immediately requests the next 2 MiB range. A slow CDN range can no
            # longer leave most of the connection pool idle near the end.
            # 6-8 connections are usually faster and more stable than 24 on
            # GitHub's CDN, which may throttle excessive parallel requests.
            block_size = 2 * 1024 * 1024
            ranges: list[tuple[int, int, Path]] = []
            for index, start in enumerate(range(0, total, block_size)):
                end = min(total - 1, start + block_size - 1)
                ranges.append((start, end, work_dir / f"part-{index:04d}.bin"))

            worker_count = min(max(1, int(max_workers)), 8, len(ranges))
            lock = threading.Lock()
            next_range = 0
            part_progress = {index: 0 for index in range(len(ranges))}
            aggregate_done = 0
            transferred_total = 0
            last_emit = 0.0

            def fetch_part(session, index: int, start: int, end: int, part_path: Path) -> int:
                nonlocal aggregate_done, transferred_total, last_emit
                expected_part = end - start + 1
                last_error: Exception | None = None
                for attempt in range(1, 4):
                    if cancel_event is not None and cancel_event.is_set():
                        raise DownloadCancelled()
                    with lock:
                        aggregate_done -= part_progress[index]
                        part_progress[index] = 0
                    part_path.unlink(missing_ok=True)
                    received = 0
                    try:
                        headers = {
                            "User-Agent": USER_AGENT,
                            "Accept-Encoding": "identity",
                            "Range": f"bytes={start}-{end}",
                        }
                        with _safe_get(url, session=session, headers=headers, stream=True,
                                       timeout=timeout) as response:
                            response.raise_for_status()
                            if response.status_code != 206:
                                raise IOError(f"Range-запрос вернул HTTP {response.status_code}, ожидался 206.")
                            _check_url(response.url)
                            expected_header = f"bytes {start}-{end}/{total}"
                            if response.headers.get("Content-Range", "").strip().lower() != expected_header.lower():
                                raise IOError("CDN вернул неправильный Content-Range для части архива.")
                            with part_path.open("wb") as output:
                                for chunk in response.iter_content(chunk_size=256 * 1024):
                                    if cancel_event is not None and cancel_event.is_set():
                                        raise DownloadCancelled()
                                    if not chunk:
                                        continue
                                    if download_control is not None:
                                        download_control.checkpoint(len(chunk), rate_limiter)
                                    output.write(chunk)
                                    received += len(chunk)
                                    now = time.monotonic()
                                    with lock:
                                        part_progress[index] = received
                                        aggregate_done += len(chunk)
                                        transferred_total += len(chunk)
                                        if now - last_emit >= 0.18 or aggregate_done >= total:
                                            last_emit = now
                                            _notify(
                                                progress, aggregate_done, total, started,
                                                f"GitHub · {worker_count} потоков: "
                                                f"{aggregate_done / 1048576:.1f} / {total / 1048576:.1f} МБ",
                                                speed_tracker, transferred_total,
                                            )
                        if received != expected_part:
                            raise IOError(f"Часть архива повреждена: {received} вместо {expected_part} байт.")
                        return received
                    except DownloadCancelled:
                        part_path.unlink(missing_ok=True)
                        raise
                    except Exception as exc:
                        last_error = exc
                        part_path.unlink(missing_ok=True)
                        if attempt < 3:
                            time.sleep(0.4 * attempt)
                raise RuntimeError(f"Не удалось получить диапазон {index + 1}: {last_error}") from last_error

            def worker_loop(worker_id: int) -> None:
                nonlocal next_range
                session = requests.Session()
                try:
                    session.headers.update({"User-Agent": USER_AGENT, "Accept-Encoding": "identity"})
                    while True:
                        if cancel_event is not None and cancel_event.is_set():
                            raise DownloadCancelled()
                        with lock:
                            if next_range >= len(ranges):
                                return
                            index = next_range
                            next_range += 1
                        start, end, part_path = ranges[index]
                        fetch_part(session, index, start, end, part_path)
                finally:
                    session.close()

            _notify(progress, 0, total, started,
                    f"GitHub Releases · динамическая загрузка, {worker_count} потоков",
                    speed_tracker)
            try:
                with ThreadPoolExecutor(max_workers=worker_count, thread_name_prefix="fiercy-update") as pool:
                    futures = [pool.submit(worker_loop, worker_id) for worker_id in range(worker_count)]
                    for future in as_completed(futures):
                        future.result()
                with temporary.open("wb") as output:
                    for _, _, part_path in ranges:
                        with part_path.open("rb") as part:
                            shutil.copyfileobj(part, output, length=1024 * 1024)
                if temporary.stat().st_size != total:
                    raise IOError("Собранный архив имеет неверный размер.")
                used_parallel = True
                log.info("Release asset downloaded with %d workers and dynamic ranges", worker_count)
            except DownloadCancelled:
                raise
            except Exception as exc:
                log.warning("Dynamic range download failed; falling back to one stream: %s", exc)
                temporary.unlink(missing_ok=True)

        if not used_parallel:
            reason = "CDN не поддержал Range-запросы" if not ranges_supported else "параллельная загрузка не удалась"
            log.warning("Using single-stream update download: %s", reason)
            _notify(progress, 0, total, started,
                    f"GitHub · один поток ({reason})", speed_tracker)
            _download_single(str(url), temporary, total, progress, cancel_event, started, timeout,
                             download_control, rate_limiter, speed_tracker)

        if cancel_event is not None and cancel_event.is_set():
            raise DownloadCancelled()
        _notify(progress, total, total, started, "Проверка целостности архива…", speed_tracker)
        actual = sha256_file(temporary)
        if actual != expected_sha256:
            raise ValueError("SHA-256 не совпал. Архив обновления удалён, текущая версия не изменена.")
        os.replace(temporary, destination)
        sidecar = destination.with_name(destination.name + ".sha256")
        sidecar_tmp = sidecar.with_suffix(sidecar.suffix + ".new")
        sidecar_tmp.write_text(expected_sha256 + "\n", encoding="ascii")
        os.replace(sidecar_tmp, sidecar)
        size = destination.stat().st_size
        _notify(progress, size, size, started, f"Загрузка завершена: {destination.name}", speed_tracker)
        return destination
    except DownloadCancelled:
        raise
    finally:
        temporary.unlink(missing_ok=True)
        shutil.rmtree(work_dir, ignore_errors=True)
