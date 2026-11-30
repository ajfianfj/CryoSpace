from pathlib import Path

from conftest import MakeCtx
from test_scanner import GB, FixedSource

from cryospace.make_room import choose_drive, plan_room, target_bytes
from cryospace.model import Category, ScanItem, Status, Text
from cryospace.scanner import DriveSummary, Scanner, ScanReport


def _i(
    item_id: str,
    cat: Category,
    size: int,
    checked: bool = False,
    drive: str = "C",
    permanent: bool = False,
) -> ScanItem:
    return ScanItem(
        item_id,
        cat,
        Text(item_id, item_id),
        Text("e", "e"),
        size,
        Status.MEASURED,
        checked,
        permanent,
        drive,
    )


ITEMS = [
    _i("user-temp", Category.SAFE_DELETE, 5 * GB, checked=True),
    _i("pip-cache", Category.SAFE_DELETE, 4 * GB, checked=True),
    _i("crash-dumps", Category.SAFE_DELETE, 1 * GB),  # not default
    _i("shader-nvidia", Category.SHADER_CACHE, 2 * GB),
    _i("hiberfil-reduced", Category.SYSTEM, 3 * GB),
    _i("restore-points", Category.SYSTEM, 10 * GB, permanent=True),
    _i("compress-software", Category.COMPRESSION, 8 * GB, checked=True),  # not available
    _i("uninstall-1", Category.UNINSTALL, 20 * GB, permanent=True),
    _i("uninstall-2", Category.UNINSTALL, 80 * GB, permanent=True),
    _i("windows-temp", Category.SAFE_DELETE, 9 * GB, checked=True, drive="D"),  # other drive
]


def _report(make_ctx: MakeCtx, free: int) -> ScanReport:
    return Scanner([FixedSource(*ITEMS)]).run_with_drive(
        make_ctx(drive="C"), DriveSummary("C", 238 * GB, free, 0, 0)
    )


def test_target_adds_ten_percent_rounded_up() -> None:
    assert target_bytes(130 * GB) == 143 * GB
    assert target_bytes(30 * GB) == 33 * GB  # no float rounding error
    assert target_bytes(1_234_000_000) == 1_400_000_000  # 1.3574 G -> 1.4 G


def test_gap_zero_when_it_already_fits(make_ctx: MakeCtx) -> None:
    plan = plan_room(_report(make_ctx, 200 * GB), target_bytes(130 * GB))
    assert plan.gap == 0 and plan.enough and plan.suggested == []


def test_defaults_alone_are_enough(make_ctx: MakeCtx) -> None:
    plan = plan_room(_report(make_ctx, 135 * GB), 143 * GB)  # gap 8 G, defaults give 9 G
    assert plan.suggested == ["user-temp", "pip-cache"]
    assert plan.enough and plan.covered == 9 * GB


def test_needs_reversible_system_before_permanent(make_ctx: MakeCtx) -> None:
    plan = plan_room(_report(make_ctx, 130 * GB), 143 * GB)  # gap 13 G
    assert plan.suggested == ["user-temp", "pip-cache", "crash-dumps", "hiberfil-reduced"]
    assert plan.enough


def test_needs_uninstall_last_largest_first(make_ctx: MakeCtx) -> None:
    plan = plan_room(_report(make_ctx, 50 * GB), 143 * GB)  # gap 93 G
    assert plan.recommended[-1] == "uninstall-2"
    assert "uninstall-1" not in plan.recommended
    assert plan.recommended.index("restore-points") < plan.recommended.index("shader-nvidia")
    assert plan.enough


def test_not_enough_even_with_everything(make_ctx: MakeCtx) -> None:
    plan = plan_room(_report(make_ctx, 0), 500 * GB)
    assert not plan.enough
    assert plan.covered == (5 + 4 + 1 + 2 + 3 + 10 + 20 + 80) * GB


def test_other_drive_and_unavailable_items_excluded(make_ctx: MakeCtx) -> None:
    plan = plan_room(_report(make_ctx, 0), 500 * GB)
    assert "windows-temp" not in plan.suggested
    assert "compress-software" not in plan.suggested


def test_chooses_drive() -> None:
    free = {"C": 20 * GB, "E": 200 * GB, "D": 50 * GB}
    libs = [Path("C:\\Steam"), Path("E:\\Games\\Steam"), Path("D:\\SteamLib")]
    assert choose_drive(libs, lambda d: free[d]) == "E"
    assert choose_drive([], lambda d: free[d], system_drive="C") == "C"
