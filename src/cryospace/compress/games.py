"""Compress one Steam game (spec §6): bench on this machine, compress, re-check, revert."""

from __future__ import annotations

import statistics
from collections.abc import Callable, Sequence, Set
from datetime import datetime
from pathlib import Path

from cryospace import steam, vdf
from cryospace.compress import bench
from cryospace.compress.software import (
    BenchFn,
    TargetResult,
    is_running,
    record_and_compress,
)
from cryospace.compress.state import State
from cryospace.compress.tree import compress_tree, decompress_tree
from cryospace.wof import Algo

CAPS = {"faster": 0.05, "smaller": 0.10}  # spec §6A: allowed extra loading time
RECHECK_MARGIN = 0.02  # measurement noise allowed on top of the cap
GAME_ALGOS = (Algo.XPRESS8K, Algo.XPRESS16K, Algo.LZX)  # XPRESS4K: slower than 8K (spike)
RECHECK_CAP = 512 * 1024 * 1024
RECHECK_MAX_FILE = 64 * 1024 * 1024  # whole files are read

Recheck = Callable[[Sequence[Path]], float]


def game_key(app_id: int) -> str:
    return f"game:{app_id}"


def is_updating(game: steam.SteamGame) -> bool:
    """True if Steam is downloading/updating it — or we can't tell (then leave it alone)."""
    manifest = game.library / "steamapps" / f"appmanifest_{game.app_id}.acf"
    try:
        data = vdf.parse(manifest.read_text(encoding="utf-8", errors="replace"))
    except (OSError, vdf.VdfError):
        return True
    return vdf.get_str(data, "AppState", "StateFlags") != "4"


def recheck_sample(folder: Path) -> list[Path]:
    """Whole files (each ≤ 64 MiB, ≤ 512 MiB in total) to time before and after."""
    out: list[Path] = []
    for sample in bench.sample_files(folder, cap=RECHECK_CAP):
        try:
            size = sample.path.stat().st_size
        except OSError:
            continue
        if size <= RECHECK_MAX_FILE and sample.path not in out:
            out.append(sample.path)
    return out


def _median_cold(paths: Sequence[Path]) -> float:
    return statistics.median(bench.cold_read(paths)[0] for _ in range(3))


def _timed(read: Recheck, paths: Sequence[Path]) -> float:
    """Seconds to read ``paths``; 0 if they can't be read (in use, deleted)."""
    if not paths:
        return 0.0
    try:
        return read(paths)
    except OSError:
        return 0.0


def compress_game(
    game: steam.SteamGame,
    mode: str,
    state: State,
    running: Set[str],
    *,
    now: datetime | None = None,
    bench_fn: BenchFn = bench.bench,
    recheck: Recheck | None = None,
) -> TargetResult:
    folder = game.install_path
    if mode == "never":
        return TargetResult(folder, "skipped_never")
    if is_running(folder, running):
        return TargetResult(folder, "skipped_running")
    if is_updating(game):
        return TargetResult(folder, "skipped_updating")
    cap = CAPS.get(mode, CAPS["faster"])
    try:
        report = bench_fn(folder, list(GAME_ALGOS), game.library)
    except (bench.NotEnoughSpace, OSError) as exc:
        return TargetResult(folder, "skipped_no_space", detail=str(exc))
    algo = bench.choose_game_algo(report.results, cap)
    if algo is None:
        return TargetResult(folder, "skipped_low_saving")

    key = game_key(game.app_id)
    previous = state.entries.get(key)
    read = recheck or _median_cold
    sample = recheck_sample(folder)
    before_seconds = _timed(read, sample)
    result = record_and_compress(key, folder, algo, state, now, compress=compress_tree)
    if result.refused:
        return TargetResult(folder, "refused", detail=result.refused)
    after_seconds = _timed(read, sample) if before_seconds else 0.0
    slower = (
        before_seconds > 0
        and after_seconds > 0
        and ((after_seconds - before_seconds) / before_seconds > cap + RECHECK_MARGIN)
    )
    if slower:
        # Undo only what this run compressed (the user's own earlier compression stays).
        undo = decompress_tree(folder, only=set(result.compressed_paths))
        if undo.errors:
            return TargetResult(folder, "revert_failed", algo, result.before, result.after)
        if previous:
            state.record(previous)
        else:
            state.remove(key)
        state.save()
        return TargetResult(folder, "reverted_slow", algo, result.before, result.before)
    entry = state.entries[key]
    return TargetResult(folder, "compressed", algo, entry.original_bytes, entry.compressed_bytes)
