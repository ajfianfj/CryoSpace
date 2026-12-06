"""The checklist's one compression row and the "choose what not to compress" dialog."""

from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar

from conftest import MakeCtx
from pytestqt.qtbot import QtBot
from test_compress_page import services
from test_scanner import GB, FixedSource
from test_shell import fake_engine

from cryospace.gui.dialogs.compress_scope import CompressScopeDialog
from cryospace.gui.pages.checklist import ChecklistPage
from cryospace.gui.shell import Shell
from cryospace.model import Category, ScanItem, Status, Text
from cryospace.scanner import DriveSummary, Scanner, ScanReport
from cryospace.settings import Settings


def _i(
    item_id: str,
    cat: Category,
    size: int | None,
    checked: bool = True,
    drive: str = "C",
    status: Status = Status.ESTIMATED,
) -> ScanItem:
    return ScanItem(
        item_id,
        cat,
        Text(f"标题{item_id}", f"T-{item_id}"),
        Text(f"说明{item_id}", f"E-{item_id}"),
        size,
        status if size is not None else Status.NOT_MEASURED,
        checked,
        False,
        drive,
    )


def _report(make_ctx: MakeCtx, *items: ScanItem) -> ScanReport:
    return Scanner([FixedSource(*items)]).run_with_drive(
        make_ctx(drive="C"), DriveSummary("C", 238 * GB, 27 * GB, 0, 0)
    )


def _page(qtbot: QtBot, make_ctx: MakeCtx, *items: ScanItem) -> ChecklistPage:
    page = ChecklistPage("zh")
    qtbot.addWidget(page)
    page.show()
    page.load(_report(make_ctx, *items))
    return page


TEMP = _i("user-temp", Category.SAFE_DELETE, 2 * GB, status=Status.MEASURED)
SOFT = _i("compress-software", Category.COMPRESSION, 5 * GB)
DRIVE = _i("compress-drive-c", Category.COMPRESSION, 3 * GB)


# --- the row -------------------------------------------------------------------------------


def test_compression_is_one_row_with_one_tick(qtbot: QtBot, make_ctx: MakeCtx) -> None:
    page = _page(qtbot, make_ctx, TEMP, SOFT, DRIVE)
    box = page.boxes["compress-drive-c"]
    assert page.boxes["compress-software"] is box
    assert box.text() == "标题compress-drive-c"  # the drive row speaks for both
    text = page.visible_text()
    assert "8.0 G（估算）" in text and "说明compress-drive-c" in text
    assert "标题compress-software" not in text
    assert page.ticked() == ["user-temp", "compress-software", "compress-drive-c"]
    box.setChecked(False)
    assert page.ticked() == ["user-temp"]
    assert "已勾选可腾出 2.0 G" in page.summary.text()


def test_row_without_numbers_says_so_and_can_still_be_ticked(
    qtbot: QtBot, make_ctx: MakeCtx
) -> None:
    page = _page(qtbot, make_ctx, _i("compress-drive-c", Category.COMPRESSION, None, False))
    assert "未测量" in page.visible_text()
    assert page.ticked() == []
    page.boxes["compress-drive-c"].setChecked(True)
    assert page.ticked() == ["compress-drive-c"]


def test_row_warns_when_games_will_take_long(qtbot: QtBot, make_ctx: MakeCtx) -> None:
    import dataclasses

    slow = dataclasses.replace(DRIVE, caveat=Text("有 9 款游戏还没压缩过", "9 games"))
    page = _page(qtbot, make_ctx, SOFT, slow)
    assert "⚠ 有 9 款游戏还没压缩过" in page.visible_text()


def test_whitelist_button_sits_under_the_row(qtbot: QtBot, make_ctx: MakeCtx) -> None:
    page = _page(qtbot, make_ctx, TEMP, DRIVE)
    assert page.scope_button is not None
    assert page.scope_button.text() == "选择不压缩的（白名单）…"
    with qtbot.waitSignal(page.scope_requested, timeout=1000):
        page.scope_button.click()


def test_compression_for_another_drive_keeps_its_own_row(qtbot: QtBot, make_ctx: MakeCtx) -> None:
    other = _i("compress-software", Category.COMPRESSION, 5 * GB, drive="D")
    page = _page(qtbot, make_ctx, DRIVE, other)
    assert page.boxes["compress-software"] is not page.boxes["compress-drive-c"]
    assert "腾出的是 D 盘空间" in page.visible_text()


def test_tick_all_and_none_reach_the_row(qtbot: QtBot, make_ctx: MakeCtx) -> None:
    page = _page(qtbot, make_ctx, TEMP, SOFT, DRIVE)
    page.tick_none()
    assert page.ticked() == []
    page.tick_all()
    assert page.ticked() == ["user-temp", "compress-software", "compress-drive-c"]


def test_reload_keeps_the_ticks(qtbot: QtBot, make_ctx: MakeCtx) -> None:
    page = _page(qtbot, make_ctx, TEMP, SOFT, DRIVE)
    page.boxes["user-temp"].setChecked(False)
    page.set_rescanning()
    assert not page.run_button.isEnabled()
    assert page.scope_button is not None and not page.scope_button.isEnabled()
    smaller = _i("compress-drive-c", Category.COMPRESSION, 1 * GB)
    page.reload(_report(make_ctx, TEMP, SOFT, smaller))
    assert page.ticked() == ["compress-software", "compress-drive-c"]
    assert "6.0 G（估算）" in page.visible_text()
    assert page.run_button.isEnabled()


# --- the dialog ----------------------------------------------------------------------------


def _dialog(qtbot: QtBot, tmp_path: Path, drive: str = "E") -> CompressScopeDialog:
    dialog = CompressScopeDialog("zh", drive, services(tmp_path, []))
    qtbot.addWidget(dialog)
    return dialog


def _labels(dialog: CompressScopeDialog) -> str:
    from PySide6.QtWidgets import QCheckBox, QLabel

    parts = [w.text() for w in dialog.findChildren(QLabel)]
    return "\n".join([*parts, *(b.text() for b in dialog.findChildren(QCheckBox))])


def test_dialog_lists_only_this_drive(qtbot: QtBot, tmp_path: Path) -> None:
    settings = Settings.load()
    settings.extra_folders = ["E:\\Photos", "D:\\Docs"]
    settings.save()
    dialog = _dialog(qtbot, tmp_path)
    assert set(dialog.boxes) == {"game:70", "folder:E:\\Photos"}
    assert all(box.isChecked() for box in dialog.boxes.values())
    assert "E 盘" in dialog.windowTitle()
    assert "C:\\Program Files\\Tool" not in _labels(dialog)
    assert set(_dialog(qtbot, tmp_path, "C").boxes) == {"soft:C:\\Program Files\\Tool"}


def test_unticking_puts_it_on_the_whitelist(qtbot: QtBot, tmp_path: Path) -> None:
    dialog = _dialog(qtbot, tmp_path)
    dialog.boxes["game:70"].setChecked(False)
    dialog.ok_button.click()
    assert dialog.changed and Settings.load().overrides == {"game:70": "never"}
    again = _dialog(qtbot, tmp_path)
    assert not again.boxes["game:70"].isChecked()
    again.boxes["game:70"].setChecked(True)
    again.ok_button.click()
    assert again.changed and Settings.load().overrides == {}


def test_ok_without_changes_changes_nothing(qtbot: QtBot, tmp_path: Path) -> None:
    settings = Settings.load()
    settings.overrides["game:70"] = "smaller"  # a per-game mode is not the whitelist
    settings.save()
    dialog = _dialog(qtbot, tmp_path)
    dialog.ok_button.click()
    assert not dialog.changed and Settings.load().overrides == {"game:70": "smaller"}


def test_cancel_saves_nothing(qtbot: QtBot, tmp_path: Path) -> None:
    dialog = _dialog(qtbot, tmp_path)
    dialog.boxes["game:70"].setChecked(False)
    dialog.pick_folders = lambda parent, lang: [Path("E:\\New")]
    dialog.add_folders()
    dialog.reject()
    assert not dialog.changed
    assert Settings.load().overrides == {} and Settings.load().extra_folders == []


def test_adding_folders_checks_each_one(qtbot: QtBot, tmp_path: Path) -> None:
    dialog = _dialog(qtbot, tmp_path)
    dialog.show()
    dialog.boxes["game:70"].setChecked(False)  # a tick changed before adding is kept
    dialog.pick_folders = lambda parent, lang: [
        Path("E:\\New"),
        Path("D:\\Elsewhere"),
        Path("E:\\坏"),
        Path("E:\\G"),  # the game's own folder
    ]
    dialog.add_folders()
    assert dialog.added == [Path("E:\\New")]
    assert "folder:E:\\New" in dialog.boxes and not dialog.boxes["game:70"].isChecked()
    notice = dialog.notice.text()
    assert dialog.notice.isVisible() and "没有添加" in notice
    assert "D:\\Elsewhere：不在 E 盘上" in notice
    assert "E:\\坏" in notice and "E:\\G" in notice
    dialog.ok_button.click()
    saved = Settings.load()
    assert saved.extra_folders == ["E:\\New"] and saved.overrides == {"game:70": "never"}


def test_empty_drive_explains_itself(qtbot: QtBot, tmp_path: Path) -> None:
    dialog = _dialog(qtbot, tmp_path, "Q")
    assert dialog.boxes == {} and "还没有找到" in _labels(dialog)


# --- from the checklist --------------------------------------------------------------------


class _Answer:
    """Stands in for the dialog: says whether the user changed the list."""

    changed = True
    seen: ClassVar[list[Any]] = []

    def __init__(self, lang: str, drive: str, services: Any, parent: Any) -> None:
        type(self).seen.append((drive, services))

    def exec(self) -> int:
        return 1


def _shell(qtbot: QtBot, make_ctx: MakeCtx, tmp_path: Path, scanned: list[str]) -> Shell:
    shell = Shell("zh", fake_engine(make_ctx, scanned))
    qtbot.addWidget(shell.window)
    shell.compress_services = services(tmp_path, [])
    shell.scope_factory = _Answer
    shell.start()
    qtbot.waitUntil(lambda: shell.report is not None, timeout=5000)
    shell.open_checklist()
    return shell


def test_changing_the_list_scans_again_and_keeps_ticks(
    qtbot: QtBot, make_ctx: MakeCtx, tmp_path: Path
) -> None:
    scanned: list[str] = []
    shell = _shell(qtbot, make_ctx, tmp_path, scanned)
    shell.checklist.boxes["pip-cache"].setChecked(False)
    _Answer.changed, _Answer.seen = True, []
    shell.checklist.scope_requested.emit()
    assert _Answer.seen[0][0] == "C"
    qtbot.waitUntil(lambda: scanned == ["C", "C"], timeout=5000)
    qtbot.waitUntil(lambda: shell.checklist.run_button.isEnabled(), timeout=5000)
    assert shell.checklist.ticked() == ["user-temp"]
    assert shell.window.stack.currentWidget() is shell.checklist


def test_closing_the_dialog_unchanged_does_not_scan(
    qtbot: QtBot, make_ctx: MakeCtx, tmp_path: Path
) -> None:
    scanned: list[str] = []
    shell = _shell(qtbot, make_ctx, tmp_path, scanned)
    _Answer.changed, _Answer.seen = False, []
    shell.checklist.scope_requested.emit()
    assert len(_Answer.seen) == 1 and scanned == ["C"]
    assert shell.checklist.run_button.isEnabled()
