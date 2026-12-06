"""Run every scan source and turn the results into a report with a capacity estimate."""

from __future__ import annotations

import dataclasses
import json
import shutil
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any

from cryospace import steam
from cryospace.model import Category, ScanContext, ScanItem, ScanSource

FALLBACK_GAME_BYTES = 60_000_000_000
MIN_GAMES_FOR_AVERAGE = 3

Progress = Callable[[str], None]


@dataclass(frozen=True)
class DriveSummary:
    drive: str
    total_bytes: int
    free_bytes: int
    steam_games_bytes: int
    steam_game_count: int

    @staticmethod
    def for_drive(drive: str, steam_root: Path | None) -> DriveSummary:
        letter = drive[:1].upper()
        usage = shutil.disk_usage(f"{letter}:\\")
        try:
            all_games = steam.load_games(steam_root) if steam_root else []
        except Exception:  # a broken Steam install must not stop the scan
            all_games = []
        games = [g for g in all_games if g.drive == letter]
        return DriveSummary(
            drive=letter,
            total_bytes=usage.total,
            free_bytes=usage.free,
            steam_games_bytes=sum(g.size_on_disk for g in games),
            steam_game_count=len(games),
        )


@dataclass(frozen=True)
class CategoryTotal:
    category: Category
    bytes: int
    items: int
    any_unmeasured: bool


@dataclass(frozen=True)
class CapacityEstimate:
    average_game_bytes: int
    average_is_fallback: bool
    reclaim_default_bytes: int
    reclaim_all_bytes: int
    more_games_default: int
    more_games_all: int
    reserved_bytes: int = 0  # rebound margin kept free for compressed things (spec §6B)


@dataclass(frozen=True)
class ScanReport:
    drive: DriveSummary
    items: list[ScanItem]
    totals: list[CategoryTotal]
    capacity: CapacityEstimate
    was_elevated: bool
    scanned_at: datetime
    failures: list[str] = dataclasses.field(default_factory=list)

    def to_json(self) -> str:
        return json.dumps(_plain(self), ensure_ascii=False, indent=2)


def _plain(value: Any) -> Any:
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: _plain(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, list):
        return [_plain(v) for v in value]
    return value


def games_gained(free: int, reclaim: int, average: int) -> int:
    return max(0, (free + reclaim) // average - free // average)


def estimate_capacity(
    drive: DriveSummary, items: Iterable[ScanItem], reserved_bytes: int = 0
) -> CapacityEstimate:
    if drive.steam_game_count >= MIN_GAMES_FOR_AVERAGE:
        average, fallback = drive.steam_games_bytes // drive.steam_game_count, False
    else:
        average, fallback = FALLBACK_GAME_BYTES, True
    here = [i for i in items if i.bytes and not i.frees_other_drive(drive.drive)]
    # Uninstalling a game you want doesn't help you "fit more games".
    reclaim_all = sum(i.bytes or 0 for i in here if i.category is not Category.UNINSTALL)
    reclaim_default = sum(i.bytes or 0 for i in here if i.default_checked)
    usable = max(0, drive.free_bytes - reserved_bytes)
    return CapacityEstimate(
        average_game_bytes=average,
        average_is_fallback=fallback,
        reclaim_default_bytes=reclaim_default,
        reclaim_all_bytes=reclaim_all,
        more_games_default=games_gained(usable, reclaim_default, average),
        more_games_all=games_gained(usable, reclaim_all, average),
        reserved_bytes=reserved_bytes,
    )


def category_totals(items: Iterable[ScanItem]) -> list[CategoryTotal]:
    items = list(items)
    totals = []
    for category in Category:
        group = [i for i in items if i.category is category]
        if group:
            totals.append(
                CategoryTotal(
                    category=category,
                    bytes=sum(i.bytes or 0 for i in group),
                    items=len(group),
                    any_unmeasured=any(i.bytes is None for i in group),
                )
            )
    return totals


class Scanner:
    def __init__(self, sources: Iterable[ScanSource]) -> None:
        self.sources = list(sources)

    @staticmethod
    def create_default(deep: bool) -> Scanner:
        from cryospace.sources import system
        from cryospace.sources.cache_rules import CacheRuleSource
        from cryospace.sources.drive_compress import DriveCompressionSource
        from cryospace.sources.software import SoftwareCompressionEstimateSource
        from cryospace.sources.uninstall import UninstallCandidateSource

        return Scanner(
            [
                CacheRuleSource.load_default(),
                *system.default_sources(deep),
                SoftwareCompressionEstimateSource.load_default(),
                DriveCompressionSource.load_default(),
                UninstallCandidateSource(),
            ]
        )

    def run(
        self, ctx: ScanContext, progress: Progress | None = None, reserved_bytes: int = 0
    ) -> ScanReport:
        return self.run_with_drive(
            ctx, DriveSummary.for_drive(ctx.drive, ctx.steam_root), progress, reserved_bytes
        )

    def run_with_drive(
        self,
        ctx: ScanContext,
        drive: DriveSummary,
        progress: Progress | None = None,
        reserved_bytes: int = 0,
    ) -> ScanReport:
        items: list[ScanItem] = []
        failures: list[str] = []
        for source in self.sources:
            name = type(source).__name__
            if progress:
                progress(name)
            try:
                items.extend(source.scan(ctx))
            except Exception as exc:  # one broken source must not sink the whole scan
                failures.append(f"{name}: {exc}")
                if progress:
                    progress(f"{name} failed: {exc}")
        return ScanReport(
            drive=drive,
            items=items,
            totals=category_totals(items),
            capacity=estimate_capacity(drive, items, reserved_bytes),
            was_elevated=ctx.is_elevated,
            scanned_at=ctx.now,
            failures=failures,
        )
