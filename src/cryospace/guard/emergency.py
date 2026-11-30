"""The 1 GB emergency space (spec §6B): always on, cannot be switched off.

A placeholder file that really occupies 1 GiB. When the disk is completely full, deleting
it is the first thing emergency mode does, so cleaning and compressing have room to work.
"""

from __future__ import annotations

import contextlib
import os
from pathlib import Path

from cryospace import win32

EMERGENCY_BYTES = 1 << 30
CREATE_ONLY_ABOVE = EMERGENCY_BYTES + 5_000_000_000  # never be the thing that fills the disk


def default_path() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA", Path.home()))
    return base / "CryoSpace" / "emergency-space.bin"


def exists(path: Path | None = None) -> bool:
    path = path or default_path()
    try:
        return path.stat().st_size >= EMERGENCY_BYTES
    except OSError:
        return False


def ensure_emergency_file(path: Path | None = None, free: int | None = None) -> bool:
    """Create the emergency file if it's missing and there is room. True if it exists."""
    path = path or default_path()
    if exists(path):
        return True
    if free is None:
        import shutil

        free = shutil.disk_usage(path.anchor or ".").free
    if free < CREATE_ONLY_ABOVE:
        return False
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "wb") as f:
            # Extending a file on NTFS allocates its clusters (it is not sparse), so the
            # space is really taken and really freed when the file is deleted.
            f.truncate(EMERGENCY_BYTES)
    except OSError:
        with contextlib.suppress(OSError):
            path.unlink()
        return False
    return True


def release_emergency_file(path: Path | None = None) -> int:
    """Delete the emergency file; returns the bytes freed (0 if there was none)."""
    path = path or default_path()
    if not path.is_file():
        return 0
    size = win32.allocated_size(path) or path.stat().st_size
    try:
        path.unlink()
    except OSError:
        return 0
    return size
