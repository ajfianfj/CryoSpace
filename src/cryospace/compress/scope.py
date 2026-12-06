"""One-click compression of one drive: what it covers and how it runs.

On a drive this is: the Steam games installed there (each benchmarked first), the folders
the user added that live there, and the programs in that drive's own "Program Files"
folders. The system drive's program folders need admin rights and stay with the
``compress-software`` action. Whatever is on the "do not compress" list is left alone.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence, Set
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from cryospace import steam
from cryospace.clean.actions import ActionResult, Outcome
from cryospace.compress import folders as folder_rules
from cryospace.compress import games as game_rules
from cryospace.compress.software import TargetResult, compress_program, soft_key
from cryospace.compress.state import State
from cryospace.model import Text
from cryospace.settings import Settings

ID_PREFIX = "compress-drive-"
# Outcomes that mean "could not do it now": the run is reported as partly done.
PROBLEMS = frozenset(
    {"skipped_running", "skipped_updating", "skipped_no_space", "refused", "revert_failed"}
)


NOTHING = Text("没有需要压缩的东西", "nothing to compress")


def item_id(drive: str) -> str:
    return f"{ID_PREFIX}{drive[:1].lower()}"


def drive_of_item(item: str) -> str | None:
    """The drive letter a ``compress-drive-x`` id names, or None if it isn't one."""
    letter = item.removeprefix(ID_PREFIX)
    if item.startswith(ID_PREFIX) and len(letter) == 1 and letter.isascii() and letter.isalpha():
        return letter.upper()
    return None


def on_drive(path: Path | str, drive: str) -> bool:
    return Path(path).drive[:1].upper() == drive[:1].upper()


@dataclass
class DriveScope:
    """Everything one-click compression covers on one drive (whitelisted items included)."""

    drive: str
    programs: list[Path] = field(default_factory=list)
    games: list[steam.SteamGame] = field(default_factory=list)
    folders: list[Path] = field(default_factory=list)


def drive_scope(
    drive: str,
    programs: Sequence[Path],
    games: Sequence[steam.SteamGame],
    extra: Sequence[Path | str],
) -> DriveScope:
    return DriveScope(
        drive[:1].upper(),
        [p for p in programs if on_drive(p, drive)],
        [g for g in games if on_drive(g.install_path, drive)],
        [Path(f) for f in extra if on_drive(f, drive)],
    )


def compress_drive(
    scope: DriveScope,
    settings: Settings,
    state: State,
    running: Set[str],
    refuse: Callable[[Path, Sequence[Path]], Text | None],
    *,
    now: datetime | None = None,
    compress_game: Callable[..., TargetResult] = game_rules.compress_game,
) -> list[TargetResult]:
    """Compress what ``scope`` holds. Games CryoSpace already compressed are not benchmarked
    again; programs and folders get a quick pass that picks up new files."""
    results = [
        compress_program(p, settings.mode_for(soft_key(p)), state, running, now=now)
        for p in scope.programs
    ]
    for game in scope.games:
        key = game_rules.game_key(game.app_id)
        if key in state.entries:
            continue
        results.append(compress_game(game, settings.mode_for(key), state, running, now=now))
    taken = [*scope.programs, *(g.install_path for g in scope.games)]
    for folder in scope.folders:
        others = [*taken, *(f for f in scope.folders if f != folder)]

        def check(f: Path, others: list[Path] = others) -> Text | None:
            return refuse(f, others)

        results += folder_rules.compress_folders([folder], settings.mode_for, state, running, check)
    return results


def merge_results(results: Sequence[ActionResult]) -> list[ActionResult]:
    """For the result page. The checklist shows compression as one row, so the two actions
    behind it (the system drive's program folders, and the rest of the drive) are reported
    as one line under the drive row's name."""
    parts = [r for r in results if r.item_id == "compress-software" or drive_of_item(r.item_id)]
    lead = next((r for r in parts if drive_of_item(r.item_id)), None)
    if lead is None or len(parts) < 2:
        return list(results)

    def idle(r: ActionResult) -> bool:  # had nothing to do
        return r.outcome is Outcome.SKIPPED and (r.message is None or r.message.en == NOTHING.en)

    busy = [r for r in parts if not idle(r)]
    notes = [r.message for r in busy if r.message]
    message = (
        Text("；".join(n.zh for n in notes), "; ".join(n.en for n in notes)) if notes else None
    )
    if not busy:
        outcome, message = Outcome.SKIPPED, NOTHING
    elif all(r.outcome is Outcome.DONE for r in busy):
        outcome = Outcome.DONE
    elif any(r.outcome in (Outcome.DONE, Outcome.PARTIAL) for r in busy):
        outcome = Outcome.PARTIAL
    else:
        outcome = busy[0].outcome
    freed = sum(r.freed_bytes or 0 for r in parts) or None
    merged = ActionResult(lead.item_id, outcome, freed, message)
    return [merged if r is lead else r for r in results if r is lead or r not in parts]
