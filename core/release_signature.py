"""Проверка подписи релиза (Ed25519). SHA-256 из того же релиза защищает только от повреждений;
подпись, сделанная приватным ключом издателя, защищает ещё и от подмены релиза."""
from __future__ import annotations

import base64
import binascii
from pathlib import Path


def public_key_b64() -> str:
    try:
        from utils.resources import app_root
        return (app_root() / "config" / "release_public_key.txt").read_text(encoding="ascii").strip()
    except (OSError, ValueError):
        return ""


def signing_configured() -> bool:
    return len(public_key_b64()) > 0


def verify(message: bytes, signature_b64: str, key_b64: str | None = None) -> bool:
    key_b64 = public_key_b64() if key_b64 is None else key_b64
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        key = Ed25519PublicKey.from_public_bytes(base64.b64decode(key_b64, validate=True))
        key.verify(base64.b64decode(signature_b64.strip(), validate=True), message)
        return True
    except (ImportError, InvalidSignature, ValueError, binascii.Error):
        return False
