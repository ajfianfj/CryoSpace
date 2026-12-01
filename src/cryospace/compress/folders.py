"""Folders the user adds to one-click compression.

Compression never changes what a file contains, but it does change how every file in the
folder is stored, so only clearly personal folders are accepted: not a whole drive, not
Windows or program folders, not a Steam library (games are benchmarked first), not a
place so broad it holds everything (the user folder, AppData), and nothing that overlaps
a folder already in the list. A folder reached through a junction is refused, so the
path shown is the folder that gets compressed.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Callable, Sequence, Set
from pathlib import Path

from cryospace import wof
from cryospace.compress.software import TargetResult, compress_program
from cryospace.compress.state import State
from cryospace.model import Text

MISSING = Text("这个文件夹不存在", "this folder does not exist")
LINKED = Text(
    "路径里有链接（junction），无法确定真正的位置", "the path goes through a link (junction)"
)
DRIVE_ROOT = Text("不能压缩整个盘，请选里面的文件夹", "not a whole drive; pick a folder in it")
NOT_NTFS = Text("这个盘不是 NTFS，不支持透明压缩", "this drive is not NTFS")
SYSTEM = Text(
    "这是系统或软件的位置（软件已经在软件列表里）",
    "this is a system or program location (programs are already listed)",
)
TOO_BROAD = Text(
    "范围太大（里面有很多软件和系统数据），请选里面具体的文件夹",
    "too broad (it holds programs and system data); pick a folder inside it",
)
STEAM = Text(
    "这是 Steam 游戏库，游戏会单独测速后压缩",
    "this is a Steam library; games are handled one by one",
)
OURS = Text("这是 CryoSpace 自己的数据文件夹", "this is CryoSpace's own data folder")
TAKEN = Text("已经在压缩列表里（或者和列表里的文件夹重叠）", "already in the list (or overlaps it)")


def _norm(path: Path | str) -> str:
    return os.path.normcase(os.path.abspath(str(path))).rstrip("\\")


def _inside(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder + "\\")


def _overlaps(a: str, b: str) -> bool:
    return _inside(a, b) or _inside(b, a)


def _linked(folder: Path) -> bool:
    current = Path(os.path.abspath(folder))
    for part in [current, *current.parents]:
        if part == Path(part.anchor):
            break
        try:
            attrs = os.lstat(part).st_file_attributes
        except OSError:
            return True
        if attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            return True
    return False


def folder_refusal(
    folder: Path,
    taken: Sequence[Path],
    *,
    windows: Path | str,
    system_dirs: Sequence[Path | str],
    broad: Sequence[Path | str],
    libraries: Sequence[Path | str],
    data_dir: Path | str,
) -> Text | None:
    """Why ``folder`` can't be added, or None if it can."""
    if not folder.is_dir():
        return MISSING
    if _linked(folder):
        return LINKED
    path = _norm(folder)
    if Path(path) == Path(Path(path).anchor):
        return DRIVE_ROOT
    if any(_overlaps(path, _norm(s)) for s in [windows, *system_dirs]):
        return SYSTEM
    if any(_inside(_norm(b), path) for b in broad):
        return TOO_BROAD
    if any(_overlaps(path, _norm(lib)) for lib in libraries):
        return STEAM
    if _overlaps(path, _norm(data_dir)):
        return OURS
    if any(_overlaps(path, _norm(t)) for t in taken):
        return TAKEN
    if not wof.supported(folder):
        return NOT_NTFS
    return None


def refusal_here(folder: Path, taken: Sequence[Path]) -> Text | None:
    """``folder_refusal`` with this PC's real Windows, program, profile and Steam folders."""
    from cryospace import steam, win32

    env = os.environ
    profile = Path(env.get("USERPROFILE", Path.home()))
    local = Path(env.get("LOCALAPPDATA", profile / "AppData" / "Local"))
    roaming = Path(env.get("APPDATA", profile / "AppData" / "Roaming"))
    root = steam.find_steam_root()
    system_dirs = [
        v
        for k in ("PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432", "PROGRAMDATA")
        if (v := env.get(k))
    ]
    return folder_refusal(
        folder,
        taken,
        windows=win32.windows_directory(),
        system_dirs=system_dirs,
        broad=[profile, profile / "AppData", local, roaming, local.parent / "LocalLow"],
        libraries=steam.load_library_paths(root) if root else [],
        data_dir=local / "CryoSpace",
    )


def folder_key(folder: Path) -> str:
    return f"folder:{folder}"


def compress_folders(
    extra: Sequence[Path],
    mode_for: Callable[[str], str],
    state: State,
    running: Set[str],
    refuse: Callable[[Path], Text | None],
) -> list[TargetResult]:
    """One-click compression of the folders the user added. Each is checked again right
    before compressing (it may have been moved or turned into a link since)."""
    results = []
    for folder in extra:
        mode = mode_for(folder_key(folder))
        if mode == "never":
            results.append(TargetResult(folder, "skipped_never"))
        elif refuse(folder) is not None:
            results.append(TargetResult(folder, "refused"))
        else:
            results.append(compress_program(folder, mode, state, running, key=folder_key(folder)))
    return results
