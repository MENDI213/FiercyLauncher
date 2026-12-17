"""Безопасное открытие внешних ссылок из недоверенного текста (описания модов и т.п.)."""
from __future__ import annotations

import ipaddress
import logging
from urllib.parse import urlsplit

log = logging.getLogger("fiercy.links")


def is_safe_external_url(url: str) -> bool:
    """Только https, без логина в адресе, без localhost/локальных IP и нестандартных схем."""
    try:
        parts = urlsplit(str(url or "").strip())
    except ValueError:
        return False
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        return False
    host = parts.hostname.lower().rstrip(".")
    if host in {"localhost"} or host.endswith((".local", ".internal", ".lan")):
        return False
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            return False
    except ValueError:
        if "." not in host:
            return False
    return len(str(url)) <= 2048


def open_external_url(url) -> bool:
    from PyQt5.QtCore import QUrl
    from PyQt5.QtGui import QDesktopServices
    text = url.toString() if hasattr(url, "toString") else str(url)
    if not is_safe_external_url(text):
        log.warning("Заблокирована небезопасная ссылка: %.120s", text)
        return False
    return QDesktopServices.openUrl(QUrl(text))
