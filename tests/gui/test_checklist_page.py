from __future__ import annotations

from conftest import MakeCtx
from pytestqt.qtbot import QtBot
from test_scanner import GB, FixedSource

from cryospace.clean.actions import ActionResult, Outcome
from cryospace.clean.executor import RunResult
from cryospace.gui.dialogs.confirm import ConfirmDialog
from cryospace.gui.pages.checklist import ChecklistPage
from cryospace.gui.pages.result import ResultPage
from cryospace.model import Category, ScanItem, Status, Text
from cryospace.scanner import DriveSummary, Scanner, ScanReport
from cryospace.steam_cloud import CloudStatus


def _i(
    item_id: str, cat: Category, size: int, checked: bool, permanent: bool = False, drive: str = "C"
) -> ScanItem:
    return ScanItem(
        item_id,
        cat,
        Text(f"标题{item_id}", f"T-{item_id}"),
        Text("说明", "explanation"),
        size,
        Status.MEASURED,
        checked,
        permanent,
        drive,
        caveat=Text("注意事项", "caveat") if cat is Category.SHADER_CACHE else None,
    )


ITEMS = [
    _i("user-temp", Category.SAFE_DELETE, 30 * GB, True),
    _i("pip-cache", Category.SAFE_DELETE, 4 * GB, True),
    _i("shader-nvidia", Category.SHADER_CACHE, 2 * GB, False),
    _i("restore-points", Category.SYSTEM, 10 * GB, False, permanent=True),
    _i("uninstall-70", Category.UNINSTALL, 50 * GB, False, permanent=True),
    _i("future-item", Category.COMPRESSION, 8 * GB, True),
    _i("windows-temp", Category.SAFE_DELETE, 1 * GB, True, drive="D"),
]


def _report(make_ctx: MakeCtx) -> ScanReport:
    return Scanner([FixedSource(*ITEMS)]).run_with_drive(
        make_ctx(drive="C"), DriveSummary("C", 238 * GB, 27 * GB, 0, 0)
    )


def _page(qtbot: QtBot, make_ctx: MakeCtx, **kw: object) -> ChecklistPage:
    page = ChecklistPage("zh")
    qtbot.addWidget(page)
    page.show()
    page.load(_report(make_ctx), **kw)  # type: ignore[arg-type]
    return page


def test_default_ticks_and_live_total(qtbot: QtBot, make_ctx: MakeCtx) -> None:
    page = _page(qtbot, make_ctx)
    assert page.ticked() == ["user-temp", "pip-cache", "windows-temp"]
    assert "已勾选可腾出 34.0 G" in page.summary.text()  # D: item not counted for C:
    page.boxes["pip-cache"].setChecked(False)
    assert "已勾选可腾出 30.0 G" in page.summary.text()


def test_tick_all_skips_shader_and_uninstall(qtbot: QtBot, make_ctx: MakeCtx) -> None:
    page = _page(qtbot, make_ctx)
    page.none_button.click()
    assert page.ticked() == []
    page.all_button.click()
    assert "shader-nvidia" not in page.ticked() and "uninstall-70" not in page.ticked()
    assert "restore-points" in page.ticked()


def test_unavailable_rows_disabled_and_badges_shown(qtbot: QtBot, make_ctx: MakeCtx) -> None:
    page = _page(qtbot, make_ctx)
    assert not page.boxes["future-item"].isEnabled()
    text = page.visible_text()
    assert "下一版本提供" in text and "[永久]" in text and "腾出的是 D 盘空间" in text
    assert "注意事项" in text


def test_need_bytes_and_preselect(qtbot: QtBot, make_ctx: MakeCtx) -> None:
    page = _page(
        qtbot, make_ctx, preselect=["pip-cache"], need_bytes=20 * GB, recommended=["restore-points"]
    )
    assert page.ticked() == ["pip-cache"]
    assert "还差 16.0 G" in page.summary.text()
    assert "标题restore-points" in page.visible_text()


def test_run_emits_ticked(qtbot: QtBot, make_ctx: MakeCtx) -> None:
    page = _page(qtbot, make_ctx)
    with qtbot.waitSignal(page.run_requested) as sig:
        page.run_button.click()
    assert sig.args == [["user-temp", "pip-cache", "windows-temp"]]
    page.none_button.click()
    assert not page.run_button.isEnabled()


# --- confirmation -------------------------------------------------------------------


def test_permanent_needs_the_ack_tick(qtbot: QtBot) -> None:
    dialog = ConfirmDialog([ITEMS[0], ITEMS[3]], {}, "zh")
    qtbot.addWidget(dialog)
    assert not dialog.ok_button.isEnabled()
    assert dialog.permanent_ack is not None
    dialog.permanent_ack.setChecked(True)
    assert dialog.ok_button.isEnabled()


def test_unsynced_uninstall_needs_its_own_tick_and_offers_backup(qtbot: QtBot) -> None:
    dialog = ConfirmDialog([ITEMS[4]], {"uninstall-70": CloudStatus.NONE}, "zh")
    qtbot.addWidget(dialog)
    assert dialog.permanent_ack is not None
    dialog.permanent_ack.setChecked(True)
    assert not dialog.ok_button.isEnabled()
    dialog.save_acks["uninstall-70"].setChecked(True)
    assert dialog.ok_button.isEnabled()
    assert dialog.backups() == []
    dialog.backup_boxes["uninstall-70"].setChecked(True)
    assert dialog.backups() == ["uninstall-70"]


def test_synced_uninstall_needs_only_permanent_ack(qtbot: QtBot) -> None:
    dialog = ConfirmDialog([ITEMS[4]], {"uninstall-70": CloudStatus.SYNCED}, "zh")
    qtbot.addWidget(dialog)
    assert dialog.permanent_ack is not None
    dialog.permanent_ack.setChecked(True)
    assert dialog.ok_button.isEnabled()
    assert "uninstall-70" not in dialog.save_acks


def test_plain_items_can_start_right_away(qtbot: QtBot) -> None:
    dialog = ConfirmDialog([ITEMS[0]], {}, "zh")
    qtbot.addWidget(dialog)
    assert dialog.permanent_ack is None and dialog.ok_button.isEnabled()


# --- result ----------------------------------------------------------------------------


def test_result_page(qtbot: QtBot) -> None:
    page = ResultPage("zh")
    qtbot.addWidget(page)
    run = RunResult(
        "C",
        [
            ActionResult("user-temp", Outcome.DONE, 5 * GB),
            ActionResult(
                "windows-temp",
                Outcome.SKIPPED_NO_ADMIN,
                None,
                Text("没有获得管理员授权", "no admin"),
            ),
        ],
        {"C": 27 * GB},
        {"C": 32 * GB},
        True,
    )
    page.show_result(
        run,
        {
            "user-temp": Text("临时文件", "Temp"),
            "windows-temp": Text("系统临时文件", "Windows temp"),
        },
        60 * GB,
    )
    text = page.visible_text()
    assert "实际腾出 5.0 G" in text and "临时文件" in text and "跳过（没有管理员授权）" in text
    with qtbot.waitSignal(page.home_clicked):
        page.home_button.click()
