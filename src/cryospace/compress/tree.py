"""Compress or decompress every file under a folder, safely.

Walks like the cleaner (``clean/files.py``): folders are held open so they can't be swapped
for a junction, reparse points are never followed. Windows' own folder is refused.
Compression never changes what programs read; it only changes how files are stored.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from pathlib import Path

from cryospace import win32, wof
from cryospace.wof import Algo, FileOutcome

# Already-compressed media and archives (spike: ~7% at best) and kernel drivers.
SKIP_EXTENSIONS = frozenset(
    {
        ".cab",
        ".msi",
        ".msp",
        ".zip",
        ".7z",
        ".rar",
        ".gz",
        ".xz",
        ".zst",
        ".lz4",
        ".mp4",
        ".mkv",
        ".webm",
        ".avi",
        ".mov",
        ".mp3",
        ".ogg",
        ".opus",
        ".flac",
        ".jpg",
        ".jpeg",
        ".png",
        ".webp",
        ".bik",
        ".bk2",
        ".usm",
        ".sys",
    }
)


@dataclass
class TreeResult:
    before: int = 0  # bytes on disk before
    after: int = 0  # bytes on disk after
    files: int = 0
    compressed: int = 0
    already: int = 0  # already compressed with this algorithm
    kept: int = 0  # Windows said it wouldn't get smaller
    skipped_ext: int = 0
    skipped_in_use: int = 0
    skipped_readonly: int = 0
    errors: int = 0
    skipped_links: int = 0  # hard-linked: the same data lives elsewhere too
    refused: str | None = None
    compressed_paths: list[str] = field(default_factory=list)  # changed by THIS run

    @property
    def saved(self) -> int:
        return max(0, self.before - self.after)


Progress = Callable[[int], None]


def _refusal(root: Path) -> str | None:
    if not root.is_dir():
        return "missing"
    try:
        st = os.lstat(root)
    except OSError:
        return "missing"
    if st.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return "reparse point"
    windows = os.path.normcase(win32.windows_directory()).rstrip("\\")
    path = os.path.normcase(os.path.abspath(win32.long_name(root))).rstrip("\\")
    if path == windows or path.startswith(windows + os.sep):
        return "windows folder"
    if not wof.supported(root):
        return "not NTFS"
    return None


def _walk(path: str, visit: Callable[[str, os.stat_result], None]) -> None:
    handle = win32.lock_directory(path)
    if handle is None:
        return
    try:
        try:
            entries = list(os.scandir(path))
        except OSError:
            return
        for entry in entries:
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if st.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT and entry.is_dir(
                follow_symlinks=False
            ):
                continue
            if entry.is_dir(follow_symlinks=False):
                _walk(entry.path, visit)
            elif not entry.is_symlink():
                visit(entry.path, st)
    finally:
        win32.close_handle(handle)


def _size(path: str, st: os.stat_result) -> int:
    size = win32.allocated_size(path)
    return size if size is not None else st.st_size


def compress_tree(
    root: Path,
    algo: Algo,
    on_progress: Progress | None = None,
    *,
    recompress: bool = False,
) -> TreeResult:
    """Compress every file under ``root`` with ``algo``.

    Files already compressed with another algorithm are left alone (the user may have
    compressed them on purpose) unless ``recompress`` is set, which callers use for
    targets CryoSpace itself compressed before. Hard-linked files are skipped: their data
    is shared with another path that may belong to someone else (even Windows)."""
    result = TreeResult()
    result.refused = _refusal(root)
    if result.refused:
        return result

    def visit(path: str, st: os.stat_result) -> None:
        result.files += 1
        before = _size(path, st)
        result.before += before
        outcome: FileOutcome | None = None
        current = wof.file_algo(path)
        if os.path.splitext(path)[1].lower() in SKIP_EXTENSIONS:
            result.skipped_ext += 1
        elif current is algo or (current is not None and not recompress):
            result.already += 1
        elif _links(path) > 1:
            result.skipped_links += 1
        else:
            outcome = wof.compress_file(path, algo)
            if outcome is FileOutcome.COMPRESSED:
                result.compressed += 1
                result.compressed_paths.append(path)
            elif outcome is FileOutcome.NOT_BENEFICIAL:
                result.kept += 1
            elif outcome is FileOutcome.IN_USE:
                result.skipped_in_use += 1
            elif outcome is FileOutcome.READ_ONLY:
                result.skipped_readonly += 1
            else:
                result.errors += 1
        result.after += _size(path, st) if outcome is FileOutcome.COMPRESSED else before
        if on_progress:
            on_progress(result.files)

    _walk(win32.long_path(root), visit)
    return result


def _links(path: str) -> int:
    try:
        return os.stat(path).st_nlink
    except OSError:
        return 2  # can't tell: treat as shared


def decompress_tree(
    root: Path,
    on_progress: Progress | None = None,
    *,
    only: Collection[str] | None = None,
) -> TreeResult:
    """Decompress every WOF file under ``root`` (or just the paths in ``only``)."""
    result = TreeResult()
    result.refused = _refusal(root)
    if result.refused:
        return result

    def visit(path: str, st: os.stat_result) -> None:
        result.files += 1
        before = _size(path, st)
        result.before += before
        if (only is None or path in only) and wof.file_algo(path) is not None:
            if wof.decompress_file(path):
                result.after += _size(path, st)
            else:
                result.errors += 1
                result.after += before
        else:
            result.after += before
        if on_progress:
            on_progress(result.files)

    _walk(win32.long_path(root), visit)
    return result
