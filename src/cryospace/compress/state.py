"""What CryoSpace has compressed, so it can be undone and its rebound margin known.

Rebound margin (spec §6B): an update can rewrite compressed files uncompressed, so the
space a target saved may come back; that much free space must stay available.
"""

from __future__ import annotations

import json
import os
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

GROWTH_FACTOR = 1.2
GROWTH_SLACK = 50_000_000


@dataclass(frozen=True)
class Entry:
    key: str  # "game:<appid>" or "soft:<absolute folder>"
    path: str
    algo: str
    original_bytes: int
    compressed_bytes: int
    time: datetime

    @property
    def saved(self) -> int:
        return max(0, self.original_bytes - self.compressed_bytes)


def default_path() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA", Path.home()))
    return base / "CryoSpace" / "compressed.json"


class State:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or default_path()
        self.entries: dict[str, Entry] = {}

    @staticmethod
    def load(path: Path | None = None) -> State:
        state = State(path)
        try:
            raw: Any = json.loads(state.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return state
        items = raw.get("entries") if isinstance(raw, dict) else None
        if not isinstance(items, list):
            return state
        for item in items:
            if not isinstance(item, dict) or not isinstance(item.get("key"), str):
                continue
            try:
                entry = Entry(
                    key=item["key"],
                    path=str(item["path"]),
                    algo=str(item["algo"]),
                    original_bytes=int(item["original_bytes"]),
                    compressed_bytes=int(item["compressed_bytes"]),
                    time=datetime.fromisoformat(item["time"]),
                )
            except (KeyError, TypeError, ValueError):
                continue
            state.entries[entry.key] = entry
        return state

    def save(self) -> bool:
        data = {
            "entries": [
                {
                    "key": e.key,
                    "path": e.path,
                    "algo": e.algo,
                    "original_bytes": e.original_bytes,
                    "compressed_bytes": e.compressed_bytes,
                    "time": e.time.isoformat(),
                }
                for e in self.entries.values()
            ]
        }
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(f"{self.path.name}.{os.getpid()}.{secrets.token_hex(3)}.tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            return False
        return True

    def record(self, entry: Entry) -> None:
        self.entries[entry.key] = entry

    def remove(self, key: str) -> None:
        self.entries.pop(key, None)

    def rebound_margin(self) -> int:
        return sum(e.saved for e in self.entries.values())

    def margin_on(self, drive: str) -> int:
        letter = drive[:1].upper()
        return sum(
            e.saved for e in self.entries.values() if Path(e.path).drive[:1].upper() == letter
        )

    def grown(self, current_size: Callable[[str], int]) -> list[Entry]:
        """Entries whose folder now takes noticeably more space than right after
        compressing (an update rewrote files uncompressed)."""
        out = []
        for e in self.entries.values():
            try:
                now = current_size(e.path)
            except OSError:
                continue
            if now > e.compressed_bytes * GROWTH_FACTOR + GROWTH_SLACK:
                out.append(e)
        return out
