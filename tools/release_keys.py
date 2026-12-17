"""Одноразовая генерация ключей подписи релизов. Запускать на СВОЁМ компьютере.

    python tools/release_keys.py generate   -> release_private.key (хранить в секрете!) и config/release_public_key.txt
    python tools/release_keys.py sign SHA256SUMS.txt -> SHA256SUMS.txt.sig  (загрузить в GitHub Release рядом с архивами)

Приватный ключ в репозиторий НЕ коммитить (*.key в .gitignore). Для CI положи его в секрет RELEASE_SIGNING_KEY.
"""
from __future__ import annotations

import base64
import os
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parents[1]


def _load_private() -> Ed25519PrivateKey:
    raw = os.environ.get("RELEASE_SIGNING_KEY") or (ROOT / "release_private.key").read_text(encoding="ascii")
    return Ed25519PrivateKey.from_private_bytes(base64.b64decode(raw.strip()))


def generate() -> None:
    target = ROOT / "release_private.key"
    if target.exists():
        raise SystemExit("release_private.key уже существует — не перезаписываю.")
    private = Ed25519PrivateKey.generate()
    raw_private = private.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                        serialization.NoEncryption())
    raw_public = private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    target.write_text(base64.b64encode(raw_private).decode("ascii"), encoding="ascii")
    (ROOT / "config" / "release_public_key.txt").write_text(base64.b64encode(raw_public).decode("ascii"), encoding="ascii")
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass
    print("Готово. Публичный ключ записан в config/release_public_key.txt (его коммитим).")
    print("Приватный ключ:", target, "— сохрани копию в надёжном месте и НЕ коммить.")


def sign(path: str) -> None:
    data = Path(path).read_bytes()
    signature = base64.b64encode(_load_private().sign(data)).decode("ascii")
    Path(path + ".sig").write_text(signature, encoding="ascii")
    print("Подпись:", path + ".sig")


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "generate":
        generate()
    elif len(sys.argv) == 3 and sys.argv[1] == "sign":
        sign(sys.argv[2])
    else:
        raise SystemExit(__doc__)
