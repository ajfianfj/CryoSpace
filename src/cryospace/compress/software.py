"""Compress one installed program (spec §6A)."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Callable, Set
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from cryospace.compress import bench
from cryospace.compress.state import Entry, State
from cryospace.compress.tree import TreeResult, compress_tree, decompress_tree
from cryospace.sizer import measure
from cryospace.wof import Algo

BENCH_CAP = 256 * 1024 * 1024  # software: a smaller sample is enough to compare LZX/16K

BenchFn = Callable[..., bench.BenchReport]


@dataclass
class TargetResult:
    path: Path
    outcome: str  # compressed / skipped_* / refused / reverted_slow
    algo: Algo | None = None
    before: int = 0
    after: int = 0
    detail: str = ""

    @property
    def saved(self) -> int:
        return max(0, self.before - self.after)


def soft_key(folder: Path) -> str:
    return f"soft:{folder}"


def is_running(folder: Path, running: Set[str]) -> bool:
    prefix = os.path.normcase(os.path.abspath(folder)).rstrip("\\") + os.sep
    return any(p.startswith(prefix) for p in running)


def bench_parent(target: Path) -> Path:
    """Where benchmark copies go: the temp folder if it's on the same drive, else next to
    the target (copies must be on the same drive to measure that drive)."""
    temp = Path(tempfile.gettempdir())
    if temp.drive.upper() == target.drive.upper():
        return temp
    return target.parent


def record_and_compress(
    key: str,
    folder: Path,
    algo: Algo,
    state: State,
    now: datetime | None,
    compress: Callable[..., TreeResult] = compress_tree,
) -> TreeResult:
    """Compress ``folder`` and keep the record right.

    The record is written BEFORE compressing, so an interrupted run (crash, Ctrl+C, power
    loss) can still be undone with ``decompress``. The original size is never lowered by a
    later run: re-compressing measures already-compressed files, and the rebound margin
    must stay the space an update could take back.
    """
    existing = state.entries.get(key)
    when = now or datetime.now(UTC)
    on_disk = measure(folder).bytes
    original = max(existing.original_bytes if existing else 0, on_disk)
    state.record(Entry(key, str(folder), algo.name, original, on_disk, when))
    state.save()
    result = compress(folder, algo, recompress=existing is not None)
    if result.refused:
        if existing:
            state.record(existing)
        else:
            state.remove(key)
        state.save()
        return result
    original = max(original, result.before)
    state.record(Entry(key, str(folder), algo.name, original, result.after, when))
    state.save()
    return result


def compress_program(
    folder: Path,
    mode: str,
    state: State,
    running: Set[str],
    *,
    now: datetime | None = None,
    bench_fn: BenchFn = bench.bench,
    key: str | None = None,
) -> TargetResult:
    if mode == "never":
        return TargetResult(folder, "skipped_never")
    if is_running(folder, running):
        return TargetResult(folder, "skipped_running")
    algo = Algo.XPRESS16K
    if mode == "smaller":
        try:
            report = bench_fn(
                folder, [Algo.XPRESS16K, Algo.LZX], bench_parent(folder), cap=BENCH_CAP
            )
            algo = bench.choose_software_algo(
                "smaller", report.results, measure(folder).bytes, report.sample_bytes
            )
        except (bench.NotEnoughSpace, OSError):
            algo = Algo.XPRESS16K
    key = key or soft_key(folder)
    result = record_and_compress(key, folder, algo, state, now)
    if result.refused:
        return TargetResult(folder, "refused", detail=result.refused)
    entry = state.entries[key]
    return TargetResult(folder, "compressed", algo, entry.original_bytes, entry.compressed_bytes)


def decompress_target(key: str, state: State) -> TargetResult | None:
    """Undo one recorded target (program or game). The record is only removed once every
    file is really decompressed, so a failed undo can be retried."""
    entry = state.entries.get(key)
    if entry is None:
        return None
    path = Path(entry.path)
    result = decompress_tree(path)
    if result.refused == "missing":  # uninstalled since: just forget it
        state.remove(key)
        state.save()
        return TargetResult(path, "missing")
    if result.refused or result.errors:
        detail = result.refused or f"{result.errors} files"
        return TargetResult(path, "partial", None, result.before, result.after, detail=detail)
    state.remove(key)
    state.save()
    return TargetResult(path, "decompressed", None, result.before, result.after)
