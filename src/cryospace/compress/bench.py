"""Measure, on this machine, how much each algorithm saves and how it changes load speed.

Ported from ``spikes/AlgoBench`` (2026-11-14 measurements). A size-weighted sample of real
files is COPIED into a temporary folder on the same drive; only the copies are compressed.
Load time is approximated by an 8-thread unbuffered ("cold") read, because single-threaded
reads exaggerate the slowdown and buffered reads measure the cache, not the disk.
"""

from __future__ import annotations

import ctypes
import os
import random
import secrets
import shutil
import statistics
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes
from dataclasses import dataclass, field
from pathlib import Path

from cryospace import win32, wof
from cryospace.compress.tree import SKIP_EXTENSIONS
from cryospace.wof import Algo

MIB = 1 << 20
DEFAULT_CAP = 1 << 30  # at most 1 GiB of samples
DEFAULT_SLICE = 64 * MIB  # big files contribute one 64 MiB slice
MIN_SAMPLE_FILE = 4096
SPARE_AFTER_SAMPLES = 2_000_000_000  # never let the bench itself fill the disk
GAME_MIN_SAVING = 0.03  # spec §6: skip games predicted to save < 3%
SOFTWARE_MAX_EXTRA_SECONDS = 1.0  # spec §6A: "smaller" falls back if LZX costs > 1 s


class NotEnoughSpace(Exception):
    pass


@dataclass(frozen=True)
class Sample:
    path: Path
    offset: int
    length: int


@dataclass(frozen=True)
class BenchResult:
    saving: float  # 0.4 = 40% smaller on disk
    slowdown: float  # 0.05 = cold reads take 5% longer; negative = faster
    seconds: float  # cold-read time of the whole sample with this algorithm


@dataclass
class BenchReport:
    sample_bytes: int
    baseline_seconds: float
    results: dict[Algo, BenchResult] = field(default_factory=dict)


def _is_reparse(path: str) -> bool:
    """Junctions and symlinks (``os.path.islink`` misses junctions)."""
    try:
        return bool(os.lstat(path).st_file_attributes & 0x400)
    except OSError:
        return True


def sample_files(
    root: Path,
    cap: int = DEFAULT_CAP,
    slice_bytes: int = DEFAULT_SLICE,
    seed: int = 42,
) -> list[Sample]:
    """Size-weighted random sample of compressible files, up to ``cap`` bytes."""
    files: list[tuple[Path, int]] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not _is_reparse(os.path.join(dirpath, d))]
        for name in filenames:
            path = Path(dirpath) / name
            if path.suffix.lower() in SKIP_EXTENSIONS:
                continue
            try:
                size = path.stat().st_size
            except OSError:
                continue
            if size >= MIN_SAMPLE_FILE:
                files.append((path, size))
    files.sort()  # deterministic before shuffling
    rng = random.Random(seed)
    weighted = sorted(files, key=lambda f: f[1] * rng.random(), reverse=True)
    picks: list[Sample] = []
    total = 0
    for path, size in weighted:
        if total >= cap:
            break
        length = min(size, slice_bytes)
        offset = 0
        if size > slice_bytes:
            offset = int(rng.random() * (size - slice_bytes)) & ~4095
        picks.append(Sample(path, offset, length))
        total += length
    return picks


# --- unbuffered parallel reads ---------------------------------------------------------

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_CreateFileW = _kernel32.CreateFileW
_CreateFileW.argtypes = [
    wintypes.LPCWSTR,
    wintypes.DWORD,
    wintypes.DWORD,
    ctypes.c_void_p,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.HANDLE,
]
_CreateFileW.restype = wintypes.HANDLE
_ReadFile = _kernel32.ReadFile
_ReadFile.argtypes = [
    wintypes.HANDLE,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
    ctypes.c_void_p,
]
_ReadFile.restype = wintypes.BOOL
_VirtualAlloc = _kernel32.VirtualAlloc
_VirtualAlloc.argtypes = [ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD, wintypes.DWORD]
_VirtualAlloc.restype = ctypes.c_void_p
_VirtualFree = _kernel32.VirtualFree
_VirtualFree.argtypes = [ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD]
_INVALID = wintypes.HANDLE(-1).value
_NO_BUFFERING = 0x20000000
_SEQUENTIAL_SCAN = 0x08000000
_BUFFER = MIB  # a multiple of every sector size; VirtualAlloc memory is page-aligned


def _read_unbuffered(path: Path) -> int:
    handle = _CreateFileW(
        win32.long_path(path), 0x80000000, 1, None, 3, _NO_BUFFERING | _SEQUENTIAL_SCAN, None
    )
    if handle in (None, _INVALID):
        raise OSError(ctypes.get_last_error(), f"cannot open {path}")
    buf = _VirtualAlloc(None, _BUFFER, 0x3000, 0x04)  # MEM_COMMIT|MEM_RESERVE, PAGE_READWRITE
    total = 0
    try:
        got = wintypes.DWORD()
        while _ReadFile(handle, buf, _BUFFER, ctypes.byref(got), None) and got.value:
            total += got.value
    finally:
        _VirtualFree(buf, 0, 0x8000)  # MEM_RELEASE
        _kernel32.CloseHandle(handle)
    return total


def cold_read(paths: Sequence[Path], threads: int = 8) -> tuple[float, int]:
    """``(seconds, bytes)`` to read every file without the file cache, ``threads`` at once."""
    start = time.perf_counter()
    with ThreadPoolExecutor(max_workers=threads) as pool:
        total = sum(pool.map(_read_unbuffered, paths))
    return time.perf_counter() - start, total


# --- the benchmark ---------------------------------------------------------------------


def _copy_sample(sample: Sample, dest: Path) -> None:
    with open(win32.long_path(sample.path), "rb") as src, open(dest, "wb") as out:
        src.seek(sample.offset)
        left = sample.length
        while left > 0:
            chunk = src.read(min(4 * MIB, left))
            if not chunk:
                break
            out.write(chunk)
            left -= len(chunk)


def _median_cold(paths: Sequence[Path], repeats: int) -> float:
    return statistics.median(cold_read(paths)[0] for _ in range(repeats))


def bench(
    root: Path,
    algos: Sequence[Algo],
    work_parent: Path,
    *,
    cap: int = DEFAULT_CAP,
    slice_bytes: int = DEFAULT_SLICE,
    repeats: int = 3,
    free_bytes: Callable[[Path], int] | None = None,
) -> BenchReport:
    """Bench ``algos`` on a sample of ``root``. Copies go to ``work_parent`` (pick a folder
    on the same drive as ``root``) and are always deleted."""
    samples = sample_files(root, cap, slice_bytes)
    sample_bytes = sum(s.length for s in samples)
    work_parent.mkdir(parents=True, exist_ok=True)
    free = (free_bytes or (lambda p: shutil.disk_usage(p).free))(work_parent)
    if sample_bytes + SPARE_AFTER_SAMPLES > free:
        raise NotEnoughSpace(f"need {sample_bytes + SPARE_AFTER_SAMPLES} bytes, have {free}")
    workdir = work_parent / f".cryospace-bench-{secrets.token_hex(4)}"
    workdir.mkdir()
    try:
        copies = []
        for n, sample in enumerate(samples):
            dest = workdir / f"{n:04d}{sample.path.suffix}"
            _copy_sample(sample, dest)
            copies.append(dest)
        report = BenchReport(sample_bytes, _median_cold(copies, repeats) if copies else 0.0)
        for algo in algos:
            with ThreadPoolExecutor(max_workers=max(1, (os.cpu_count() or 2) // 2)) as pool:
                list(pool.map(lambda c, a=algo: wof.compress_file(c, a), copies))
            on_disk = sum(win32.allocated_size(c) or c.stat().st_size for c in copies)
            seconds = _median_cold(copies, repeats) if copies else 0.0
            base = report.baseline_seconds or 1e-9
            report.results[algo] = BenchResult(
                saving=1 - on_disk / sample_bytes if sample_bytes else 0.0,
                slowdown=(seconds - base) / base,
                seconds=seconds,
            )
            for c in copies:
                wof.decompress_file(c)
        return report
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def choose_game_algo(results: dict[Algo, BenchResult], cap: float) -> Algo | None:
    """Most saving algorithm whose cold reads are at most ``cap`` slower; ``None`` if none
    qualifies or the best saving is under 3%."""
    allowed = [(r.saving, algo) for algo, r in results.items() if r.slowdown <= cap]
    if not allowed:
        return None
    saving, algo = max(allowed, key=lambda t: t[0])
    return algo if saving >= GAME_MIN_SAVING else None


def choose_software_algo(
    mode: str,
    results: dict[Algo, BenchResult] | None,
    program_bytes: int,
    sample_bytes: int,
) -> Algo:
    """spec §6A: faster → XPRESS16K; smaller → LZX unless reading the whole program would
    take more than one extra second than with XPRESS16K."""
    if mode != "smaller" or not results or not sample_bytes:
        return Algo.XPRESS16K
    lzx, x16 = results.get(Algo.LZX), results.get(Algo.XPRESS16K)
    if lzx is None or x16 is None:
        return Algo.XPRESS16K
    extra = (lzx.seconds - x16.seconds) * program_bytes / sample_bytes
    return Algo.LZX if extra <= SOFTWARE_MAX_EXTRA_SECONDS else Algo.XPRESS16K
