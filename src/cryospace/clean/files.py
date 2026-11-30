"""Delete old files under a cache folder, safely.

* The folder must pass :func:`cryospace.clean.guard.check_root` first.
* Junctions and symbolic links are never followed (links themselves are left alone).
* Files that are in use or protected are skipped, not forced.
* The folder itself is kept; sub-folders that end up empty are removed.
"""

from __future__ import annotations

import contextlib
import os
import stat
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from cryospace import win32
from cryospace.clean.guard import check_root
from cryospace.sizer import is_old


@dataclass
class DeleteResult:
    freed_bytes: int = 0
    deleted_files: int = 0
    skipped_files: int = 0
    refused: str | None = None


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
    try:
        entries = list(os.scandir(path))
    except OSError:
        return
    for entry in entries:
        try:
            st = entry.stat(follow_symlinks=False)
        except OSError:
            result.skipped_files += 1
            continue
        reparse = bool(st.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)
        if entry.is_dir(follow_symlinks=False):
            if not reparse:
                _clean_dir(entry.path, cutoff, cluster, result, is_root=False)
            continue
        if entry.is_symlink():
            continue
        if cutoff is not None and not is_old(st, cutoff):
            continue
        size = win32.allocated_size(entry.path)
        if size is None:
            size = win32.round_to_cluster(st.st_size, cluster)
        try:
            os.unlink(entry.path)
        except OSError:
            result.skipped_files += 1
            continue
        result.freed_bytes += size
        result.deleted_files += 1
    if not is_root:
        with contextlib.suppress(OSError):
            os.rmdir(path)  # only succeeds when empty
