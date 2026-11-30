"""装新游戏，帮我腾地方": how much is missing and which checklist items would cover it."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from cryospace import steam
from cryospace.checklist import default_ids, is_available
from cryospace.model import Category, ScanItem
from cryospace.scanner import ScanReport

# spec §4: install size × 1.1
ROUND_TO = 100_000_000  # 0.1 GB
REVERSIBLE_SYSTEM = ("hiberfil-reduced", "compact-os")
MAX_PRETICK_TIER = 2  # never pre-tick permanent system items, shader caches or uninstalls


@dataclass(frozen=True)
class RoomPlan:
    target: int
    free: int
    gap: int
    suggested: list[str] = field(default_factory=list)  # pre-ticked: safe and reversible
    covered: int = 0
    # Also needed to close the gap, but permanent (system or uninstall): shown, never ticked.
    recommended: list[str] = field(default_factory=list)

    @property
    def enough(self) -> bool:
        return self.covered >= self.gap


def target_bytes(required: int) -> int:
    # Integer maths: 30 GB × 1.1 in floats is 33.000000000000004 GB and would round up.
    return -(-required * 11 // (10 * ROUND_TO)) * ROUND_TO


def choose_drive(
    libraries: Sequence[Path], free: Callable[[str], int], system_drive: str = "C"
) -> str:
    """The Steam library drive with the most free space (system drive if no Steam)."""
    drives = usable_drives(libraries, free)
    if not drives:
        return system_drive
    return max(drives, key=lambda d: drives[d])


def usable_drives(libraries: Sequence[Path], free: Callable[[str], int]) -> dict[str, int]:
    """Library drive → free bytes, skipping drives that are unplugged or unreadable."""
    out: dict[str, int] = {}
    for drive in dict.fromkeys(steam.drive_letter(lib) for lib in libraries if lib.drive):
        try:
            out[drive] = free(drive)
        except OSError:
            continue
    return out


def _tier(item: ScanItem, defaults: set[str]) -> int:
    """Lower tiers are suggested first: cheapest and safest ways to free space."""
    if item.id in defaults:
        return 0
    if item.category is Category.SAFE_DELETE:
        return 1
    if item.category is Category.SYSTEM:
        return 2 if item.id in REVERSIBLE_SYSTEM else 3
    if item.category is Category.SHADER_CACHE:
        return 4
    if item.category is Category.UNINSTALL:
        return 5
    return 6


def plan_room(report: ScanReport, target: int) -> RoomPlan:
    free = report.drive.free_bytes
    gap = max(0, target - free)
    if gap == 0:
        return RoomPlan(target, free, 0)
    defaults = set(default_ids(report))
    candidates = [
        i
        for i in report.items
        if is_available(i) and i.bytes and not i.frees_other_drive(report.drive.drive)
    ]
    # Within a tier keep checklist order, except uninstalls: biggest first, so as few games
    # as possible have to go.
    order = {i.id: n for n, i in enumerate(report.items)}
    candidates.sort(
        key=lambda i: (
            _tier(i, defaults),
            -(i.bytes or 0) if i.category is Category.UNINSTALL else order[i.id],
        )
    )
    suggested: list[str] = []
    recommended: list[str] = []
    covered = 0
    for item in candidates:
        tier = _tier(item, defaults)
        if covered >= gap and tier > 0:
            break
        (suggested if tier <= MAX_PRETICK_TIER else recommended).append(item.id)
        covered += item.bytes or 0
    return RoomPlan(target, free, gap, suggested, covered, recommended)
