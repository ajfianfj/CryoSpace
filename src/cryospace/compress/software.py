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
from cryospace.compress.tree import compress_tree, decompress_tree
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


def compress_program(
    folder: Path,
    mode: str,
    state: State,
    running: Set[str],
    *,
    now: datetime | None = None,
    bench_fn: BenchFn = bench.bench,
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
    result = compress_tree(folder, algo)
    if result.refused:
        return TargetResult(folder, "refused", detail=result.refused)
    state.record(
        Entry(
            soft_key(folder),
            str(folder),
            algo.name,
            result.before,
            result.after,
            now or datetime.now(UTC),
        )
    )
    state.save()
    return TargetResult(folder, "compressed", algo, result.before, result.after)


def decompress_target(key: str, state: State) -> TargetResult | None:
    """Undo one recorded target (program or game)."""
    entry = state.entries.get(key)
    if entry is None:
        return None
    path = Path(entry.path)
    result = decompress_tree(path)
    if result.refused == "missing":  # uninstalled since: just forget it
        state.remove(key)
        state.save()
        return TargetResult(path, "missing")
    state.remove(key)
    state.save()
    return TargetResult(path, "decompressed", None, result.before, result.after)
