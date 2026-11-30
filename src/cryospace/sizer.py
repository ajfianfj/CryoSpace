"""Measure how much disk space a folder really uses, safely.

* Never follows junctions or symbolic links (no double counting, no infinite loops).
* Counts allocated size, so already-compressed files report what they really occupy.
* Folders we're not allowed to read make the result ``partial`` instead of failing.
"""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryospace import win32

# Files whose on-disk size differs from their length: ask Windows instead of rounding.
_SPECIAL = (
    stat.FILE_ATTRIBUTE_COMPRESSED
    | stat.FILE_ATTRIBUTE_SPARSE_FILE
    | stat.FILE_ATTRIBUTE_REPARSE_POINT
)


ASK_SIZE_FROM = 64 * 1024


@dataclass(frozen=True)
class SizeResult:
    bytes: int
    partial: bool
    access_denied: bool
    logical_bytes: int = 0  # file lengths before any compression


def is_old(st: os.stat_result, cutoff: float) -> bool:
    """Old means BOTH modified and created before ``cutoff``.

    Installers unpack archives into Temp keeping the archive's old modification times,
    so the modification time alone would call a file that is in use right now "old".
    """
    created = getattr(st, "st_birthtime", st.st_ctime)  # st_ctime is creation time on Windows
    return st.st_mtime <= cutoff and created <= cutoff


def is_reparse_dir(path: Path | str) -> bool:
    """True for junctions, directory symlinks and other reparse-point folders."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    return stat.S_ISDIR(st.st_mode) and bool(
        st.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def measure(
    root: Path | str,
    min_age: timedelta | None = None,
    now: datetime | None = None,
    *,
    dedupe_hardlinks: bool = False,
) -> SizeResult:
    """Total allocated bytes under ``root``.

    With ``min_age``, files modified more recently than ``now - min_age`` are skipped
    (they may still be in use). ``dedupe_hardlinks`` counts each hard-linked file once;
    it costs an extra stat per file, so only use it where hard links are common
    (Windows.old).
    """
    root = Path(root)
    if is_reparse_dir(root):
        # A junctioned folder's data lives somewhere else (often another drive).
        return SizeResult(0, False, False)
    cutoff = None
    if min_age is not None:
        cutoff = ((now or datetime.now(UTC)) - min_age).timestamp()
    cluster = win32.cluster_size(root)

    total = 0
    logical = 0
    partial = False
    seen_links: set[tuple[int, int]] = set()
    # The long-path prefix lifts the 260-character limit for everything below the root.
    stack = [win32.long_path(root)]
    first = True
    while stack:
        current = stack.pop()
        try:
            entries = list(os.scandir(current))
        except FileNotFoundError:
            if first:
                return SizeResult(0, False, False)
            partial = True
            continue
        except NotADirectoryError:
            if first:
                return SizeResult(0, False, False)
            partial = True
            continue
        except OSError:
            if first:
                return SizeResult(0, False, True)
            partial = True
            continue
        first = False
        for entry in entries:
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError:
                partial = True
                continue
            attrs = st.st_file_attributes
            if entry.is_dir(follow_symlinks=False):
                if not attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    stack.append(entry.path)
                continue
            if entry.is_symlink():
                continue
            if cutoff is not None and not is_old(st, cutoff):
                continue
            if dedupe_hardlinks:
                try:
                    full = os.stat(entry.path, follow_symlinks=False)
                except OSError:
                    full = None
                if full is not None and full.st_nlink > 1:
                    key = (full.st_dev, full.st_ino)
                    if key in seen_links:
                        continue
                    seen_links.add(key)
            logical += st.st_size
            # WOF-compressed files show no attribute in listings, so ask Windows for the
            # real size of every file big enough to matter.
            if attrs & _SPECIAL or st.st_size >= ASK_SIZE_FROM:
                size = win32.allocated_size(entry.path)
                total += size if size is not None else win32.round_to_cluster(st.st_size, cluster)
            else:
                total += win32.round_to_cluster(st.st_size, cluster)
    return SizeResult(total, partial, False, logical)
