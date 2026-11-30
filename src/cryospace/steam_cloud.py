"""Steam Cloud save status, from Steam's own per-user ``remotecache.vdf`` files."""

from __future__ import annotations

from enum import Enum
from pathlib import Path

from cryospace import vdf


class CloudStatus(Enum):
    SYNCED = "synced"  # every file Steam tracks for this game is marked synced
    NONE = "none"  # Steam tracks no cloud files for this game
    UNKNOWN = "unknown"  # something isn't synced, or we couldn't read the record


def save_folders(steam_root: Path, app_id: int) -> list[Path]:
    """``userdata/<user>/<app_id>`` for every local Steam user that has one."""
    userdata = steam_root / "userdata"
    if not userdata.is_dir():
        return []
    return [p for p in userdata.glob(f"*/{app_id}") if p.is_dir()]


def cloud_status(steam_root: Path, app_id: int) -> tuple[CloudStatus, int]:
    """``(status, number of cloud files)`` across all local Steam users.

    SYNCED only when at least one file exists and every file has ``syncstate`` "1".
    Anything unreadable makes the answer UNKNOWN — never SYNCED.
    """
    files = 0
    all_synced = True
    for folder in save_folders(steam_root, app_id):
        cache = folder / "remotecache.vdf"
        if not cache.is_file():
            all_synced = False  # another Steam user's saves for this game aren't tracked
            continue
        try:
            data = vdf.parse(cache.read_text(encoding="utf-8", errors="replace"))
        except (OSError, vdf.VdfError):
            return CloudStatus.UNKNOWN, files
        for value in vdf.get_dict(data, str(app_id)).values():
            if not isinstance(value, dict):
                continue  # ChangeNumber, OSType
            files += 1
            if vdf.get_str(value, "syncstate") != "1":
                all_synced = False
    if files == 0:
        return CloudStatus.NONE, 0
    return (CloudStatus.SYNCED if all_synced else CloudStatus.UNKNOWN), files
