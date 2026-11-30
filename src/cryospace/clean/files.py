"""Delete old files under a cache folder, safely.

* The folder must pass :func:`cryospace.clean.guard.check_root` first.
* Junctions and symbolic links are never followed (links themselves are left alone).
* Every folder is held open while it is cleaned, without delete sharing, so nobody can
  rename it and put a junction in its place halfway through (a classic cleaner attack).
* Folders named ``steamapps`` are never entered: game files are never deleted.
* Files that are in use or protected are skipped, not forced.
* The folder itself is kept; sub-folders that end up empty are removed.
"""

from __future__ import annotations

import contextlib
import os
import stat
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from cryospace import win32
from cryospace.clean.guard import check_root
from cryospace.sizer import is_old

# Test seam: called with each folder's path right after it has been locked.
_on_enter_dir: Callable[[str], None] | None = None

NEVER_ENTER = frozenset({"steamapps"})

_unlink = os.unlink
_rmdir = os.rmdir


@dataclass
class DeleteResult:
    freed_bytes: int = 0
    deleted_files: int = 0
    skipped_files: int = 0
    refused: str | None = None
    skipped_dirs: int = 0


def delete_old_files(
    root: Path,
    cutoff: float | None,
    steam_libraries: Sequence[Path] = (),
    profile: Path | None = None,
) -> DeleteResult:
    """Delete files under ``root`` that are old (see :func:`cryospace.sizer.is_old`);
    with ``cutoff=None`` every file counts as old."""
    result = DeleteResult()
    reason = check_root(root, steam_libraries, profile)
    if reason is not None:
        result.refused = reason
        return result
    cluster = win32.cluster_size(root)
    _clean_dir(win32.long_path(root), cutoff, cluster, result, is_root=True)
    return result


def _clean_dir(
    path: str, cutoff: float | None, cluster: int, result: DeleteResult, *, is_root: bool
) -> None:
    handle = win32.lock_directory(path)
    if handle is None:  # became a junction, vanished, or can't be opened
        result.skipped_dirs += 1
        return
    try:
        if _on_enter_dir is not None:
            _on_enter_dir(path)
        try:
            entries = list(os.scandir(path))
        except OSError:
            result.skipped_dirs += 1
            return
        for entry in entries:
            _clean_entry(entry, cutoff, cluster, result)
    finally:
        win32.close_handle(handle)
    if not is_root:
        with contextlib.suppress(OSError):
            _rmdir(path)  # only succeeds when empty


def _clean_entry(
    entry: os.DirEntry[str], cutoff: float | None, cluster: int, result: DeleteResult
) -> None:
    try:
        st = entry.stat(follow_symlinks=False)
    except OSError:
        result.skipped_files += 1
        return
    reparse = bool(st.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    if entry.is_dir(follow_symlinks=False):
        if not reparse and entry.name.lower() not in NEVER_ENTER:
            _clean_dir(entry.path, cutoff, cluster, result, is_root=False)
        return
    if entry.is_symlink():
        return
    if cutoff is not None and not is_old(st, cutoff):
        return
    size = win32.allocated_size(entry.path)
    if size is None:
        size = win32.round_to_cluster(st.st_size, cluster)
    try:
        _unlink(entry.path)
    except OSError:
        result.skipped_files += 1
        return
    result.freed_bytes += size
    result.deleted_files += 1
