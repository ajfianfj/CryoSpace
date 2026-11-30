"""Compress one Steam game (spec §6): bench on this machine, compress, re-check, revert."""

from __future__ import annotations

from collections.abc import Callable, Sequence, Set
from datetime import UTC, datetime
from pathlib import Path

from cryospace import steam, vdf
from cryospace.compress import bench
from cryospace.compress.software import BenchFn, TargetResult, is_running
from cryospace.compress.state import Entry, State
from cryospace.compress.tree import compress_tree, decompress_tree
from cryospace.wof import Algo

CAPS = {"faster": 0.05, "smaller": 0.10}  # spec §6A: allowed extra loading time
RECHECK_MARGIN = 0.02  # measurement noise allowed on top of the cap
GAME_ALGOS = (Algo.XPRESS8K, Algo.XPRESS16K, Algo.LZX)  # XPRESS4K: slower than 8K (spike)
RECHECK_CAP = 512 * 1024 * 1024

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


def _cold_seconds(paths: Sequence[Path]) -> float:
    return bench.cold_read(paths)[0]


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

    # Re-check on the real files: time a sample before and after compressing.
    read = recheck or _cold_seconds
    sample = list(dict.fromkeys(s.path for s in bench.sample_files(folder, cap=RECHECK_CAP)))
    before_seconds = read(sample) if sample else 0.0
    result = compress_tree(folder, algo)
    if result.refused:
        return TargetResult(folder, "refused", detail=result.refused)
    after_seconds = read(sample) if sample else 0.0
    if (
        before_seconds > 0
        and (after_seconds - before_seconds) / before_seconds > cap + RECHECK_MARGIN
    ):
        decompress_tree(folder)
        return TargetResult(folder, "reverted_slow", algo, result.before, result.before)
    state.record(
        Entry(
            game_key(game.app_id),
            str(folder),
            algo.name,
            result.before,
            result.after,
            now or datetime.now(UTC),
        )
    )
    state.save()
    return TargetResult(folder, "compressed", algo, result.before, result.after)
