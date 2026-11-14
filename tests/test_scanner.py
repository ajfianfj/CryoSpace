from collections.abc import Iterable
from pathlib import Path

import pytest
from conftest import MakeCtx

from cryospace import steam
from cryospace.model import Category, ScanContext, ScanItem, Status, Text
from cryospace.scanner import FALLBACK_GAME_BYTES, DriveSummary, Scanner

GB = 1_000_000_000


def _item(
    item_id: str,
    category: Category,
    size: int | None,
    checked: bool,
    drive: str = "C",
) -> ScanItem:
    return ScanItem(
        id=item_id,
        category=category,
        title=Text("t", "t"),
        explanation=Text("e", "e"),
        bytes=size,
        status=Status.MEASURED if size is not None else Status.NEEDS_ADMIN,
        default_checked=checked,
        permanent=False,
        frees_drive=drive,
    )


class FixedSource:
    def __init__(self, *items: ScanItem) -> None:
        self.items = items

    def scan(self, ctx: ScanContext) -> Iterable[ScanItem]:
        return self.items


class BrokenSource:
    def scan(self, ctx: ScanContext) -> Iterable[ScanItem]:
        raise RuntimeError("boom")


def _drive(free: int, games: int = 0, game_bytes: int = 0) -> DriveSummary:
    return DriveSummary("C", 238 * GB, free, game_bytes, games)


def test_capacity_counts_gained_games(make_ctx: MakeCtx) -> None:
    scanner = Scanner([FixedSource(_item("a", Category.SAFE_DELETE, 40 * GB, True))])
    report = scanner.run_with_drive(make_ctx(drive="C"), _drive(27 * GB))
    cap = report.capacity
    assert cap.average_game_bytes == FALLBACK_GAME_BYTES == 60 * GB
    assert cap.average_is_fallback
    assert cap.reclaim_default_bytes == 40 * GB
    assert cap.more_games_default == 1  # floor(67/60) - floor(27/60)


def test_reclaim_all_excludes_uninstall_and_other_drive_items(make_ctx: MakeCtx) -> None:
    scanner = Scanner(
        [
            FixedSource(
                _item("safe", Category.SAFE_DELETE, 10 * GB, True),
                _item("shader", Category.SHADER_CACHE, 5 * GB, False),
                _item("uninstall", Category.UNINSTALL, 80 * GB, False),
                _item("elsewhere", Category.SYSTEM, 7 * GB, False, drive="D"),
                _item("soft", Category.COMPRESSION, 8 * GB, True),
            )
        ]
    )
    cap = scanner.run_with_drive(make_ctx(drive="C"), _drive(0)).capacity
    assert cap.reclaim_default_bytes == 18 * GB
    assert cap.reclaim_all_bytes == 23 * GB


def test_fewer_than_3_games_uses_fallback_average(make_ctx: MakeCtx) -> None:
    cap = Scanner([]).run_with_drive(make_ctx(), _drive(0, games=2, game_bytes=20 * GB)).capacity
    assert cap.average_game_bytes == FALLBACK_GAME_BYTES and cap.average_is_fallback


def test_three_games_uses_their_average(make_ctx: MakeCtx) -> None:
    cap = Scanner([]).run_with_drive(make_ctx(), _drive(0, games=3, game_bytes=150 * GB)).capacity
    assert cap.average_game_bytes == 50 * GB and not cap.average_is_fallback


def test_no_steam_uses_fallback_average(make_ctx: MakeCtx, tmp_path: Path) -> None:
    summary = DriveSummary.for_drive(tmp_path.drive[:1], steam_root=None)
    assert summary.steam_game_count == 0
    report = Scanner([]).run_with_drive(make_ctx(steam_root=None), summary)
    assert report.capacity.average_is_fallback


def test_drive_summary_counts_steam_games_on_drive(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    d = tmp_path.drive[:1].upper()
    games = [
        steam.SteamGame(1, "a", Path(f"{d}:\\a"), Path(f"{d}:\\"), 10 * GB, None),
        steam.SteamGame(2, "b", Path("Q:\\b"), Path("Q:\\"), 99 * GB, None),
    ]
    monkeypatch.setattr(steam, "load_games", lambda root: games)
    summary = DriveSummary.for_drive(d, steam_root=Path("x"))
    assert (summary.steam_game_count, summary.steam_games_bytes) == (1, 10 * GB)
    assert summary.total_bytes > 0


def test_null_bytes_items_excluded_from_sums_flag_unmeasured(make_ctx: MakeCtx) -> None:
    scanner = Scanner(
        [
            FixedSource(
                _item("a", Category.SYSTEM, None, False),
                _item("b", Category.SYSTEM, 3 * GB, False),
            )
        ]
    )
    report = scanner.run_with_drive(make_ctx(drive="C"), _drive(0))
    [total] = [t for t in report.totals if t.category is Category.SYSTEM]
    assert total.bytes == 3 * GB and total.items == 2 and total.any_unmeasured
    assert report.capacity.reclaim_all_bytes == 3 * GB


def test_throwing_source_is_skipped_scan_completes(make_ctx: MakeCtx) -> None:
    messages: list[str] = []
    scanner = Scanner([BrokenSource(), FixedSource(_item("a", Category.SAFE_DELETE, GB, True))])
    report = scanner.run_with_drive(make_ctx(drive="C"), _drive(0), progress=messages.append)
    assert [i.id for i in report.items] == ["a"]
    assert any("boom" in m for m in messages)


def test_report_to_json_roundtrips_basic_fields(make_ctx: MakeCtx) -> None:
    import json

    scanner = Scanner([FixedSource(_item("a", Category.SAFE_DELETE, GB, True))])
    data = json.loads(scanner.run_with_drive(make_ctx(drive="C"), _drive(GB)).to_json())
    assert data["items"][0]["id"] == "a"
    assert data["items"][0]["category"] == "safe_delete"
    assert data["capacity"]["reclaim_default_bytes"] == GB


def test_failed_sources_are_recorded_in_report(make_ctx: MakeCtx) -> None:
    report = Scanner([BrokenSource()]).run_with_drive(make_ctx(drive="C"), _drive(0))
    assert report.failures == ["BrokenSource: boom"]


def test_drive_summary_survives_broken_steam(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def boom(root: Path) -> list[steam.SteamGame]:
        raise ValueError("corrupt")

    monkeypatch.setattr(steam, "load_games", boom)
    summary = DriveSummary.for_drive(tmp_path.drive[:1], steam_root=Path("x"))
    assert summary.steam_game_count == 0
