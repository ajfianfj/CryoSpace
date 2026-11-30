"""Caches and leftovers described by a data table (``data/cache_rules.json``)."""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import timedelta
from importlib import resources
from pathlib import Path
from typing import Any

from cryospace import steam
from cryospace.model import Category, ScanContext, ScanItem, Status, Text
from cryospace.sizer import measure

STEAMLIB = "{steamlib}"


@dataclass(frozen=True)
class CacheRule:
    id: str
    category: Category
    paths: tuple[str, ...]
    min_age_hours: int
    title: Text
    explanation: Text
    caveat: Text | None = None

    @staticmethod
    def from_json(raw: dict[str, Any]) -> CacheRule:
        caveat = raw.get("caveat")
        return CacheRule(
            id=raw["id"],
            category=Category(raw["category"]),
            paths=tuple(raw["paths"]),
            min_age_hours=int(raw.get("min_age_hours", 0)),
            title=Text(**raw["title"]),
            explanation=Text(**raw["explanation"]),
            caveat=Text(**caveat) if caveat else None,
        )


class CacheRuleSource:
    def __init__(self, rules: Iterable[CacheRule]) -> None:
        self.rules = list(rules)

    @staticmethod
    def load_default() -> CacheRuleSource:
        text = resources.files("cryospace").joinpath("data/cache_rules.json").read_text("utf-8")
        return CacheRuleSource(CacheRule.from_json(r) for r in json.loads(text))

    def scan(self, ctx: ScanContext) -> Iterator[ScanItem]:
        libraries = steam.load_library_paths(ctx.steam_root) if ctx.steam_root else []
        for rule in self.rules:
            if any(STEAMLIB in p for p in rule.paths):
                used: set[str] = set()
                for lib in libraries:
                    drive = steam.drive_letter(lib) or ctx.system_drive
                    suffix = drive.lower()
                    n = 2
                    while suffix in used:
                        suffix, n = f"{drive.lower()}{n}", n + 1
                    used.add(suffix)
                    paths = [Path(p.replace(STEAMLIB, str(lib))) for p in rule.paths]
                    item = self._measure(rule, f"{rule.id}-{suffix}", paths, drive, ctx)
                    if item:
                        yield item
            else:
                expanded = [ctx.expand(p) for p in rule.paths]
                paths = [p for p in expanded if p is not None]
                if not paths:
                    continue
                drive = steam.drive_letter(paths[0]) or ctx.system_drive
                item = self._measure(rule, rule.id, paths, drive, ctx)
                if item:
                    yield item

    @staticmethod
    def _measure(
        rule: CacheRule, item_id: str, paths: Sequence[Path], drive: str, ctx: ScanContext
    ) -> ScanItem | None:
        min_age = timedelta(hours=rule.min_age_hours) if rule.min_age_hours else None
        total, partial, denied = 0, False, False
        for p in paths:
            r = measure(p, min_age=min_age, now=ctx.now)
            total += r.bytes
            partial |= r.partial
            denied |= r.access_denied
        if denied and total == 0:
            if ctx.is_elevated:
                return None
            status, size = Status.NEEDS_ADMIN, None
        elif total == 0:
            return None
        else:
            status, size = (Status.PARTIAL if partial or denied else Status.MEASURED), total
        return ScanItem(
            id=item_id,
            category=rule.category,
            title=rule.title,
            explanation=rule.explanation,
            bytes=size,
            status=status,
            default_checked=rule.category is Category.SAFE_DELETE,
            permanent=False,
            frees_drive=drive,
            caveat=rule.caveat,
            paths=tuple(str(p) for p in paths),
            min_age_hours=rule.min_age_hours,
        )
