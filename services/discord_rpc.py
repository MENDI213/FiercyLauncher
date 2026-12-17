"""Discord Rich Presence для FiercyLauncher.

Принципы:
* ничего здесь не может уронить лаунчер: все исключения перехватываются;
* работа идёт в отдельном потоке, GUI никогда не ждёт Discord;
* если Discord закрыт — тихие повторные попытки с растущей паузой (5 → 60 с);
* частые смены статуса объединяются (Discord ограничивает частоту обновлений).
"""
from __future__ import annotations

import asyncio
import logging
import threading
import time
from dataclasses import dataclass, field

from config.app_config import load_discord_config

log = logging.getLogger("fiercy.discord")

MIN_UPDATE_INTERVAL = 4.0
RETRY_MIN, RETRY_MAX = 5.0, 60.0

PAGE_STATUS = {
    0: ("В лаунчере", "Главная — готов к игре", "play"),
    1: ("Моды и сборки", "Выбирает сборки и моды", "mods"),
    2: ("FiercyCity", "Смотрит проекты FiercyCity", "city"),
    3: ("Настройки", "Настраивает лаунчер", "settings"),
    4: ("Обновления и логи", "Проверяет обновления", "updates"),
}


@dataclass
class Presence:
    details: str = "В лаунчере"
    state: str = "Готов к игре"
    large_image: str = ""
    large_text: str = "FiercyLauncher"
    small_image: str = ""
    small_text: str = ""
    start: int | None = None
    key: tuple = field(default=())

    def payload(self, buttons: list[dict]) -> dict:
        data = {"details": self.details[:128], "state": self.state[:128], "large_text": self.large_text[:128]}
        if self.large_image:
            data["large_image"] = self.large_image
        if self.small_image:
            data["small_image"] = self.small_image
            if self.small_text:
                data["small_text"] = self.small_text[:128]
        if self.start:
            data["start"] = int(self.start)
        if buttons:
            data["buttons"] = buttons[:2]
        return data


class DiscordPresence:
    def __init__(self, enabled: bool = True, application_id: str | None = None):
        cfg = load_discord_config()
        self._cfg = cfg
        self._app_id = application_id if application_id is not None else cfg.get("application_id", "")
        self._assets = cfg.get("assets", {})
        self._buttons = [b for b in cfg.get("buttons", [])
                         if isinstance(b, dict) and str(b.get("url", "")).startswith("https://") and b.get("label")]
        self._enabled = bool(enabled)
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._pending: Presence | None = None
        self._connected = False
        self._session_start = int(time.time())
        self._game_start: int | None = None
        self._last = Presence()
        self.status = "disabled" if not enabled else ("no_app_id" if not self._app_id else "idle")

    # -------------------------------------------------------------- жизненный цикл
    @property
    def available(self) -> bool:
        return bool(self._app_id)

    def start(self) -> None:
        if not self._enabled:
            return
        if not self._app_id:
            self.status = "no_app_id"
            log.info("Discord RPC выключен: не задан Application ID (config/discord.json).")
            return
        if self._thread and self._thread.is_alive():
            return
        try:
            import pypresence  # noqa: F401
        except Exception as exc:  # библиотека не установлена
            self.status = "no_library"
            log.warning("pypresence недоступен: %s", exc)
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="DiscordPresence", daemon=True)
        self._thread.start()
        self.launcher_started()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        thread = self._thread
        if thread and thread.is_alive():
            thread.join(timeout=1.5)
        self._thread = None

    def set_enabled(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if enabled == self._enabled:
            return
        self._enabled = enabled
        if enabled:
            self.status = "idle"
            self.start()
        else:
            self.stop()
            self.status = "disabled"

    # -------------------------------------------------------------- публичные статусы
    def launcher_started(self) -> None:
        self._submit(self._make("В лаунчере", "Готов к игре", "launcher", "start", self._session_start))

    def set_page(self, index: int) -> None:
        details, state, asset = PAGE_STATUS.get(index, PAGE_STATUS[0])
        self._submit(self._make(details, state, asset, f"page{index}", self._session_start))

    def selecting_version(self, version: str) -> None:
        self._submit(self._make("Выбирает версию", version or "Minecraft", "minecraft", "select:" + version,
                                self._session_start))

    def launching(self, version: str, pack: str = "") -> None:
        self._submit(self._make("Запускает Minecraft", pack or version or "Minecraft",
                                "fiercyzombi" if pack.lower().startswith("fiercyzombi") else "minecraft",
                                "launch:" + version, int(time.time())))

    def in_game(self, version: str, pack: str = "") -> None:
        self._game_start = self._game_start or int(time.time())
        is_zombi = pack.lower().startswith("fiercyzombi")
        details = "Играет в FiercyZombi" if is_zombi else "В игре"
        state = version or "Minecraft"
        self._submit(self._make(details, state, "fiercyzombi" if is_zombi else "minecraft",
                                "game:" + version + pack, self._game_start))

    def game_closed(self) -> None:
        self._game_start = None
        self._submit(self._make("В лаунчере", "Готов к игре", "launcher", "closed", self._session_start))

    # -------------------------------------------------------------- внутреннее
    def _make(self, details: str, state: str, small: str, key: str, start: int | None) -> Presence:
        return Presence(details=details, state=state, large_image=self._assets.get("large", ""),
                        large_text="FiercyLauncher · FiercyCity", small_image=self._assets.get(small, ""),
                        small_text=details, start=start, key=(key,))

    def _submit(self, presence: Presence) -> None:
        self._last = presence
        if not self._enabled or not self._thread:
            return
        with self._lock:
            self._pending = presence
        self._wake.set()

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        rpc = None
        delay = RETRY_MIN
        last_sent = 0.0
        last_key: tuple | None = None
        try:
            from pypresence import Presence as RPC
        except Exception:
            self.status = "no_library"
            return
        while not self._stop.is_set():
            try:
                if rpc is None:
                    rpc = RPC(self._app_id, loop=loop)
                    rpc.connect()
                    self._connected, self.status, delay = True, "connected", RETRY_MIN
                    last_key = None
                    with self._lock:
                        self._pending = self._pending or self._last
                self._wake.wait(timeout=2.0)
                self._wake.clear()
                if self._stop.is_set():
                    break
                with self._lock:
                    presence = self._pending
                if presence is None or presence.key == last_key:
                    continue
                wait = MIN_UPDATE_INTERVAL - (time.monotonic() - last_sent)
                if wait > 0:
                    self._stop.wait(wait)
                    with self._lock:
                        presence = self._pending or presence
                rpc.update(**presence.payload(self._buttons))
                last_sent, last_key = time.monotonic(), presence.key
                with self._lock:
                    if self._pending is presence:
                        self._pending = None
            except Exception as exc:  # Discord закрыт / pipe оборван / библиотека упала
                self._connected = False
                self.status = "waiting"
                log.debug("Discord RPC: %s", exc)
                try:
                    if rpc is not None:
                        rpc.close()
                except Exception:
                    pass
                rpc = None
                self._stop.wait(delay)
                delay = min(RETRY_MAX, delay * 1.7)
        try:
            if rpc is not None:
                rpc.clear()
                rpc.close()
        except Exception:
            pass
        try:
            loop.close()
        except Exception:
            pass
        self._connected = False
