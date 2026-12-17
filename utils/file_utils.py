"""Small filesystem helpers shared by download workers (Windows-safe)."""
from __future__ import annotations

import logging
import time
from pathlib import Path


def safe_unlink(path: str | Path, *, attempts: int = 10,
                initial_delay: float = 0.08,
                logger: logging.Logger | None = None,
                description: str = "temporary file") -> bool:
    """Best-effort delete with short retries for Windows antivirus/indexer locks.

    A transient WinError 32 must never replace the original network/checksum error
    that caused cleanup. Returns False when the OS keeps the file locked; callers
    should log it and continue surfacing the original exception.
    """
    target = Path(path)
    log = logger or logging.getLogger("fiercy.files")
    attempts = max(1, min(30, int(attempts)))
    for attempt in range(attempts):
        try:
            target.unlink(missing_ok=True)
            return True
        except FileNotFoundError:
            return True
        except PermissionError:
            if attempt + 1 >= attempts:
                log.warning("Не удалось удалить %s после %s попыток: %s", description, attempts, target)
                return False
            time.sleep(initial_delay * (attempt + 1))
        except OSError as exc:
            log.warning("Не удалось удалить %s: %s (%s)", description, target, exc)
            return False
    return False


def close_file_descriptor(fd: int) -> None:
    """Close a raw descriptor before unlinking its temporary file on Windows."""
    if int(fd) < 0:
        return
    try:
        import os
        os.close(int(fd))
    except OSError:
        # The descriptor may already have been wrapped/closed by os.fdopen.
        pass
