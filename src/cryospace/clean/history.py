"""A log of reversible changes (hibernation size, CompactOS) so they can be undone."""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cryospace.clean.actions import ActionResult, Outcome, undo_command
from cryospace.model import CommandRunner, Text

Launcher = Callable[[Sequence[str]], "int | None"]
UNDO_TIMEOUT = 3600  # compact /compactos:never can take a long time


@dataclass(frozen=True)
class HistoryEntry:
    time: datetime
    item_id: str
    title: Text
    undo: list[str]


def default_path() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA", Path.home()))
    return base / "CryoSpace" / "history.jsonl"


def _append(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def _now() -> str:
    return datetime.now(UTC).isoformat()


def record(
    results: Sequence[ActionResult], titles: Mapping[str, Text], path: Path | None = None
) -> None:
    """Remember every successful result that can be reversed. Only the item id is stored;
    the undo command is always the built-in one (see ``actions.undo_command``)."""
    path = path or default_path()
    for r in results:
        if undo_command(r.item_id) and r.outcome in (Outcome.DONE, Outcome.PARTIAL):
            title = titles.get(r.item_id, Text(r.item_id, r.item_id))
            _append(
                path,
                {
                    "time": _now(),
                    "item_id": r.item_id,
                    "title": {"zh": title.zh, "en": title.en},
                },
            )


def mark_undone(item_id: str, path: Path | None = None) -> None:
    _append(path or default_path(), {"time": _now(), "item_id": item_id, "undone": True})


def _lines(path: Path) -> list[dict[str, Any]]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    out = []
    for line in text.splitlines():
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict) and isinstance(value.get("item_id"), str):
            out.append(value)
    return out


def undoable(path: Path | None = None) -> list[HistoryEntry]:
    """Newest reversible change per item that hasn't been undone since."""
    latest: dict[str, HistoryEntry | None] = {}
    for raw in _lines(path or default_path()):
        item_id = raw["item_id"]
        if raw.get("undone"):
            latest[item_id] = None
            continue
        command = undo_command(item_id)
        if command is None:
            continue  # not a reversible item: never trust what the file says
        try:
            latest[item_id] = HistoryEntry(
                time=datetime.fromisoformat(raw["time"]),
                item_id=item_id,
                title=Text(**raw["title"]),
                undo=command,
            )
        except (KeyError, TypeError, ValueError):
            continue
    return [e for e in latest.values() if e is not None]


def undo(
    entry: HistoryEntry,
    runner: CommandRunner,
    is_elevated: bool,
    launcher: Launcher,
    path: Path | None = None,
) -> Outcome:
    """Reverse ``entry``. Unelevated, an elevated copy runs
    ``_run-undo <item> <history file>`` instead (it may run as another account, so it is
    told which history file to read)."""
    path = path or default_path()
    if not is_elevated:
        code = launcher(["_run-undo", entry.item_id, str(path)])
        if code is None:
            return Outcome.SKIPPED_NO_ADMIN
        return Outcome.DONE if code == 0 else Outcome.FAILED
    command = undo_command(entry.item_id)
    if command is None:
        return Outcome.FAILED
    exe, *args = command
    result = runner.run(exe, args, UNDO_TIMEOUT)
    if not result.ok:
        return Outcome.FAILED
    mark_undone(entry.item_id, path)
    return Outcome.DONE
