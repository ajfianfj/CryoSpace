"""Last line of defence before deleting anything under a folder."""

from __future__ import annotations

import os
import stat
from collections.abc import Sequence
from pathlib import Path

from cryospace import win32

MIN_COMPONENTS = 3  # e.g. C:\ + Users + name

# Folders under the user profile that hold the user's own files.
PROFILE_FOLDERS = (
    "Desktop",
    "Documents",
    "Downloads",
    "Pictures",
    "Music",
    "Videos",
    "OneDrive",
    "AppData",
)


def _norm(p: Path | str) -> str:
    return os.path.normcase(os.path.abspath(win32.long_name(p))).rstrip("\\/")


def _is_within(path: Path | str, parent: Path | str) -> bool:
    child, base = _norm(path), _norm(parent)
    return child == base or child.startswith(base + os.sep)


def protected_folders(profile: Path | None) -> list[Path]:
    """Folders that must never be a cleaning root (nor any folder above them)."""
    out = [Path(win32.windows_directory()), Path(win32.system_directory())]
    for var in (
        "PROGRAMFILES",
        "PROGRAMFILES(X86)",
        "PROGRAMW6432",
        "PROGRAMDATA",
        "LOCALAPPDATA",
        "APPDATA",
        "USERPROFILE",
        "PUBLIC",
    ):
        value = os.environ.get(var)
        if value:
            out.append(Path(value))
    for base in {p for p in (profile, os.environ.get("USERPROFILE")) if p}:
        out.extend(Path(base) / name for name in PROFILE_FOLDERS)
        out.append(Path(base))
    return out


def _reparse_in_path(path: Path) -> bool:
    for parent in path.parents:
        if parent == Path(parent.anchor):
            break
        try:
            st = os.lstat(parent)
        except OSError:
            return True
        if stat.S_ISLNK(st.st_mode) or st.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            return True
    return False


def check_root(
    path: Path,
    steam_libraries: Sequence[Path],
    profile: Path | None,
    protected: Sequence[Path] | None = None,
) -> str | None:
    """``None`` if it is safe to delete old files under ``path``; otherwise the reason."""
    try:
        st = os.lstat(path)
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
    if _reparse_in_path(absolute):
        return "reparse point in path"
    for library in steam_libraries:
        common = library / "steamapps" / "common"
        if _is_within(absolute, common):
            return "inside game folder"
        if _is_within(common, absolute):
            return "contains game folder"
    if profile is not None and _norm(absolute) == _norm(profile):
        return "profile folder"
    for folder in protected if protected is not None else protected_folders(profile):
        if _is_within(folder, absolute):  # the folder itself, or something above it
            return "protected folder"
    return None
