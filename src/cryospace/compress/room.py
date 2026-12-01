"""Decompressing gives the space back to the files, so it needs that space free first.

If the drive is short, other things on the same drive that aren't compressed yet (and
aren't on the "do not compress" list) are compressed first: the user's added folders,
then Steam games, then programs. If it is still short, nothing is decompressed and the
user is told how much to free up.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from cryospace import steam
from cryospace.compress.folders import folder_key
from cryospace.compress.games import game_key
from cryospace.compress.software import TargetResult, decompress_target, soft_key
from cryospace.compress.state import Entry, State
from cryospace.display import gb
from cryospace.settings import Settings

HEADROOM = 1_000_000_000  # left free after decompressing, so the drive isn't full
Progress = Callable[[str], None]
MakeRoom = Callable[[str, int, Progress], None]  # (drive, free bytes wanted, progress)


@dataclass
class Candidate:
    key: str
    kind: str  # folder / game / software
    path: Path
    game: steam.SteamGame | None = None


def growth(entry: Entry) -> int:
    """How much bigger the files get when decompressed."""
    return max(0, entry.original_bytes - entry.compressed_bytes)


def _drive(path: Path | str) -> str:
    return Path(path).drive[:1].upper()


def room_candidates(
    drive: str,
    settings: Settings,
    state: State,
    extra: Sequence[Path],
    games: Sequence[steam.SteamGame],
    programs: Sequence[Path],
) -> list[Candidate]:
    """What could be compressed on ``drive`` to make room, in the order to try it."""
    found = [Candidate(folder_key(f), "folder", f) for f in extra]
    found += [Candidate(game_key(g.app_id), "game", g.install_path, g) for g in games]
    found += [Candidate(soft_key(p), "software", p) for p in programs]
    return [
        c
        for c in found
        if _drive(c.path) == drive.upper()
        and settings.mode_for(c.key) != "never"
        and c.key not in state.entries
    ]


def decompress_making_room(
    key: str,
    load_state: Callable[[], State],
    free: Callable[[str], int],
    make_room: MakeRoom,
    progress: Progress,
    lang: str,
    *,
    decompress: Callable[[str, State], TargetResult | None] = decompress_target,
) -> TargetResult | None:
    """Decompress one recorded target, making room first if the drive is short.

    Outcome "no_space" means nothing was decompressed; ``after`` is how much is missing."""
    entry = load_state().entries.get(key)
    if entry is None:
        return None
    drive = _drive(entry.path)
    need = growth(entry) + HEADROOM
    if free(drive) < need:
        progress(
            f"{drive} 盘空间不够解压（需要 {gb(need)}），先压缩其他东西腾出空间……"
            if lang == "zh"
            else f"Not enough space on {drive}: to decompress (needs {gb(need)}); "
            "compressing other things first…"
        )
        make_room(drive, need, progress)
        missing = need - free(drive)
        if missing > 0:
            return TargetResult(Path(entry.path), "no_space", after=missing)
    return decompress(key, load_state())  # reloaded: making room changed the records
