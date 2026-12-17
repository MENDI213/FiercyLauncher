"""Связка окна лаунчера с Discord Rich Presence. Никогда не бросает исключений наружу."""
from __future__ import annotations

import logging

from services.discord_rpc import DiscordPresence

log = logging.getLogger("fiercy.ui.presence")


class PresenceMixin:
    def _init_presence(self) -> None:
        enabled = self.settings.value("discord/enabled", True, type=bool)
        self.presence = DiscordPresence(enabled=enabled)
        try:
            self.presence.start()
        except Exception:
            log.exception("Discord RPC не запустился")
        self._update_discord_status_label()

    def _presence_call(self, name: str, *args) -> None:
        try:
            getattr(self.presence, name)(*args)
        except Exception:
            log.debug("Discord RPC: вызов %s не удался", name, exc_info=True)

    def _discord_toggled(self, enabled: bool) -> None:
        self.settings.setValue("discord/enabled", bool(enabled))
        self._presence_call("set_enabled", bool(enabled))
        if enabled:
            self._presence_call("set_page", self.stack.currentIndex())
        self._update_discord_status_label()

    def _update_discord_status_label(self) -> None:
        label = getattr(self, "discord_status_label", None)
        if label is None:
            return
        status = getattr(self.presence, "status", "disabled")
        label.setText({
            "disabled": "Выключено.",
            "no_app_id": "Нужен Application ID: впиши его в config/discord.json или переменную FIERCY_DISCORD_APP_ID.",
            "no_library": "Установи библиотеку: pip install pypresence",
            "connected": "Подключено к Discord.",
            "waiting": "Discord не запущен — лаунчер подключится сам, как только он откроется.",
            "idle": "Подключаюсь к Discord…",
        }.get(status, ""))

    def _selected_pack_name(self, version_id: str) -> str:
        try:
            profile = self._fiercyzombi_profile()
            if profile and str(profile.get("installed_version_id", "")) == str(version_id):
                return "FiercyZombi"
        except Exception:
            pass
        return ""
