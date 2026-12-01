"""Compress or decompress every file under a folder, safely.

Walks like the cleaner (``clean/files.py``): folders are held open so they can't be swapped
for a junction, reparse points are never followed. Windows' own folder is refused.
Compression never changes what programs read; it only changes how files are stored.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Callable, Collection
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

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

# Files worked on at once. Measured on a copy of a 424 MB program folder (9593 files) on
# an SSD: one at a time 95.6 s, 4 at once 25.0 s, 8 at once 17.1 s, 16 at once 13.9 s.
WORKERS = max(2, min(16, os.cpu_count() or 2))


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


class _Done(NamedTuple):
    path: str
    kind: str  # a TreeResult counter name, or "untouched"
    before: int
    after: int


def _walk(path: str, found: Callable[[str, os.stat_result], None], held: list[int]) -> None:
    """Find every file. Each folder is opened without delete/rename sharing and stays open
    (in ``held``) until the caller has finished with all the files, so no folder can be
    swapped for a junction while files in it are still being worked on."""
    handle = win32.lock_directory(path)
    if handle is None:
        return
    held.append(handle)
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
            _walk(entry.path, found, held)
        elif not entry.is_symlink():
            found(entry.path, st)


def _each_file(
    root: str, work: Callable[[str, os.stat_result], _Done], done: Callable[[_Done], None]
) -> None:
    """Run ``work`` on every file under ``root``, ``WORKERS`` files at a time (Windows
    compresses each file on the calling thread, so one at a time leaves the other cores
    idle). ``done`` sees the results in walk order, on the caller's thread."""
    held: list[int] = []
    pool = ThreadPoolExecutor(max_workers=WORKERS)
    try:
        futures: list[Future[_Done]] = []
        _walk(root, lambda path, st: futures.append(pool.submit(work, path, st)), held)
        for future in futures:
            done(future.result())
    finally:
        pool.shutdown(wait=True, cancel_futures=True)  # no file is still being worked on
        for handle in held:
            win32.close_handle(handle)


def _size(path: str, st: os.stat_result) -> int:
    size = win32.allocated_size(path)
    return size if size is not None else st.st_size


_OUTCOME_KIND = {
    FileOutcome.COMPRESSED: "compressed",
    FileOutcome.NOT_BENEFICIAL: "kept",
    FileOutcome.IN_USE: "skipped_in_use",
    FileOutcome.READ_ONLY: "skipped_readonly",
}


def _compress_one(path: str, st: os.stat_result, algo: Algo, recompress: bool) -> _Done:
    before = _size(path, st)
    current = wof.file_algo(path)
    if os.path.splitext(path)[1].lower() in SKIP_EXTENSIONS:
        return _Done(path, "skipped_ext", before, before)
    if current is algo or (current is not None and not recompress):
        return _Done(path, "already", before, before)
    if _links(path) > 1:
        return _Done(path, "skipped_links", before, before)
    outcome = wof.compress_file(path, algo)
    kind = _OUTCOME_KIND.get(outcome, "errors")
    return _Done(path, kind, before, _size(path, st) if kind == "compressed" else before)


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

    def done(d: _Done) -> None:
        result.files += 1
        result.before += d.before
        result.after += d.after
        setattr(result, d.kind, getattr(result, d.kind) + 1)
        if d.kind == "compressed":
            result.compressed_paths.append(d.path)
        if on_progress:
            on_progress(result.files)

    _each_file(
        win32.long_path(root), lambda path, st: _compress_one(path, st, algo, recompress), done
    )
    return result


def _links(path: str) -> int:
    try:
        return os.stat(path).st_nlink
    except OSError:
        return 2  # can't tell: treat as shared


def _decompress_one(path: str, st: os.stat_result, only: Collection[str] | None) -> _Done:
    before = _size(path, st)
    if (only is None or path in only) and wof.file_algo(path) is not None:
        if wof.decompress_file(path):
            return _Done(path, "untouched", before, _size(path, st))
        return _Done(path, "errors", before, before)
    return _Done(path, "untouched", before, before)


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

    def done(d: _Done) -> None:
        result.files += 1
        result.before += d.before
        result.after += d.after
        if d.kind == "errors":
            result.errors += 1
        if on_progress:
            on_progress(result.files)

    _each_file(win32.long_path(root), lambda path, st: _decompress_one(path, st, only), done)
    return result
