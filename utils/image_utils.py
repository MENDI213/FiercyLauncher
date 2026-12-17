"""Small defensive helpers for image payloads used by the launcher."""
from __future__ import annotations

import struct

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def strip_invalid_png_profiles(payload: bytes) -> bytes:
    """Remove optional iCCP chunks before libpng decodes third-party PNGs.

    Broken embedded ICC profiles are common in mod icons and remote artwork.
    The image pixels remain unchanged; only the optional colour profile is dropped.
    Non-PNG payloads and malformed files are returned untouched.
    """
    if not isinstance(payload, (bytes, bytearray)):
        return bytes(payload)
    data = bytes(payload)
    if not data.startswith(PNG_SIGNATURE):
        return data
    out = bytearray(PNG_SIGNATURE)
    pos = len(PNG_SIGNATURE)
    changed = False
    try:
        while pos + 12 <= len(data):
            size = struct.unpack(">I", data[pos:pos + 4])[0]
            end = pos + 12 + size
            if end > len(data):
                return data
            kind = data[pos + 4:pos + 8]
            if kind == b"iCCP":
                changed = True
            else:
                out.extend(data[pos:end])
            pos = end
            if kind == b"IEND":
                break
    except (struct.error, OverflowError):
        return data
    return bytes(out) if changed else data
