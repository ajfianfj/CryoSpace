from datetime import UTC, datetime

import pytest
from conftest import MakeCtx
from test_scanner import GB, FixedSource, _drive

from cryospace.clean.plan import CleanPlan, PlanItem, build_plan
from cryospace.model import Category, ScanItem, Status, Text
from cryospace.scanner import Scanner, ScanReport


def _scan_item(item_id: str, category: Category, paths: tuple[str, ...] = ()) -> ScanItem:
    return ScanItem(
        item_id,
        category,
        Text("标题", "Title"),
        Text("e", "e"),
        GB,
        Status.MEASURED,
        category is Category.SAFE_DELETE,
        item_id == "restore-points",
        "C",
        paths=paths,
        min_age_hours=24 if item_id == "user-temp" else 0,
    )


def _report(make_ctx: MakeCtx) -> ScanReport:
    items = [
        _scan_item("user-temp", Category.SAFE_DELETE, (r"C:\Users\me\AppData\Local\Temp",)),
        _scan_item("restore-points", Category.SYSTEM),
        _scan_item("compress-software", Category.COMPRESSION),
    ]
    return Scanner([FixedSource(*items)]).run_with_drive(make_ctx(drive="C"), _drive(0))


def test_build_plan_uses_item_paths_and_rejects_unavailable_ids(make_ctx: MakeCtx) -> None:
    report = _report(make_ctx)
    plan = build_plan(report, ["user-temp", "restore-points"])
    assert [i.id for i in plan.items] == ["user-temp", "restore-points"]
    assert plan.items[0].paths == (r"C:\Users\me\AppData\Local\Temp",)
    assert plan.items[0].min_age_hours == 24
    assert plan.items[1].permanent
    with pytest.raises(ValueError, match="compress-software"):
        build_plan(report, ["compress-software"])
    with pytest.raises(ValueError, match="nope"):
        build_plan(report, ["nope"])


def test_plan_json_roundtrip() -> None:
    plan = CleanPlan(
        "C",
        [PlanItem("user-temp", Text("临时", "temp"), (r"C:\x",), 24, False)],
        datetime(2026, 11, 30, 8, 0, tzinfo=UTC),
        r"E:\Steam",
        r"C:\Users\me",
    )
    assert CleanPlan.from_json(plan.to_json()) == plan
