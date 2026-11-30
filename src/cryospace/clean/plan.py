"""What the user ticked, frozen into a plan that can be handed to an elevated process.

The plan stores absolute paths resolved by the user's own (unelevated) scan, so an
elevated copy running under a different administrator account still cleans the right
user's folders.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from cryospace.model import Text

if TYPE_CHECKING:
    from cryospace.scanner import ScanReport


@dataclass(frozen=True)
class PlanItem:
    id: str
    title: Text
    paths: tuple[str, ...]
    min_age_hours: int
    permanent: bool


@dataclass(frozen=True)
class CleanPlan:
    drive: str
    items: list[PlanItem]
    created_at: datetime
    steam_root: str | None
    profile: str | None

    def to_json(self) -> str:
        return json.dumps(
            {
                "drive": self.drive,
                "created_at": self.created_at.isoformat(),
                "steam_root": self.steam_root,
                "profile": self.profile,
                "items": [
                    {
                        "id": i.id,
                        "title": {"zh": i.title.zh, "en": i.title.en},
                        "paths": list(i.paths),
                        "min_age_hours": i.min_age_hours,
                        "permanent": i.permanent,
                    }
                    for i in self.items
                ],
            },
            ensure_ascii=False,
            indent=2,
        )

    @staticmethod
    def from_json(text: str) -> CleanPlan:
        raw: dict[str, Any] = json.loads(text)
        return CleanPlan(
            drive=raw["drive"],
            created_at=datetime.fromisoformat(raw["created_at"]),
            steam_root=raw.get("steam_root"),
            profile=raw.get("profile"),
            items=[
                PlanItem(
                    id=i["id"],
                    title=Text(**i["title"]),
                    paths=tuple(i["paths"]),
                    min_age_hours=int(i["min_age_hours"]),
                    permanent=bool(i["permanent"]),
                )
                for i in raw["items"]
            ],
        )

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.to_json(), encoding="utf-8")


def build_plan(
    report: ScanReport,
    selected: Iterable[str],
    steam_root: Path | None = None,
    profile: Path | None = None,
) -> CleanPlan:
    """Plan for the ticked item ids, in checklist order. Unknown ids or ids this version
    can't execute raise ``ValueError``."""
    from cryospace.clean.actions import action_for

    wanted = list(dict.fromkeys(selected))
    by_id = {i.id: i for i in report.items}
    unknown = [i for i in wanted if i not in by_id]
    if unknown:
        raise ValueError(f"unknown items: {', '.join(unknown)}")
    unavailable = [i for i in wanted if action_for(i) is None]
    if unavailable:
        raise ValueError(f"not available in this version: {', '.join(unavailable)}")
    chosen = set(wanted)
    return CleanPlan(
        drive=report.drive.drive,
        created_at=report.scanned_at,
        steam_root=str(steam_root) if steam_root else None,
        profile=str(profile) if profile else None,
        items=[
            PlanItem(i.id, i.title, i.paths, i.min_age_hours, i.permanent)
            for i in report.items
            if i.id in chosen
        ],
    )
