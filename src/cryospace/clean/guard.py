"""Last line of defence before deleting anything under a folder."""

from __future__ import annotations

import os
import stat
from collections.abc import Sequence
from pathlib import Path

MIN_COMPONENTS = 3  # e.g. C:\ + Users + name


def _norm(p: Path) -> str:
    return os.path.normcase(os.path.abspath(p)).rstrip("\\/")


def _is_within(path: Path, parent: Path) -> bool:
    child, base = _norm(path), _norm(parent)
    return child == base or child.startswith(base + os.sep)


def check_root(path: Path, steam_libraries: Sequence[Path], profile: Path | None) -> str | None:
    """``None`` if it is safe to delete old files under ``path``; otherwise the reason."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return "missing"
    except OSError:
        return "missing"
    if stat.S_ISLNK(st.st_mode) or st.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return "reparse point"
    if not stat.S_ISDIR(st.st_mode):
        return "not a directory"
    absolute = Path(os.path.abspath(path))
    if _norm(absolute) == _norm(Path(absolute.anchor)):
        return "drive root"
    if len(absolute.parts) < MIN_COMPONENTS:
        return "too shallow"
    for library in steam_libraries:
        if _is_within(absolute, library / "steamapps" / "common"):
            return "inside game folder"
    if profile is not None and _norm(absolute) == _norm(profile):
        return "profile folder"
    return None
