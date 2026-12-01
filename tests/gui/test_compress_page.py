from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pytestqt.qtbot import QtBot

from cryospace import steam
from cryospace.compress.folders import TAKEN
from cryospace.compress.software import TargetResult
from cryospace.compress.state import Entry, State
from cryospace.gui.pages.compress import CompressPage, CompressServices
from cryospace.model import Text
from cryospace.settings import Settings

GB = 1_000_000_000
NOW = datetime(2026, 12, 1, tzinfo=UTC)
OLD = "soft:C:\\Apps\\Old"


def services(
    tmp_path: Path, runs: list[str], decompress_outcome: str = "decompressed"
) -> CompressServices:
    state = State(tmp_path / "c.json")
    state.record(Entry(OLD, "C:\\Apps\\Old", "XPRESS16K", 10 * GB, 4 * GB, NOW))

    def compress_all(progress: Any) -> list[str]:
        progress("Tool: 已压缩")
        runs.append("compress")
        return ["Tool: 已压缩", "G: 已压缩"]

    def decompress(key: str, progress: Any) -> TargetResult | None:
        runs.append(f"decompress {key}")
        progress("正在解压")
        if decompress_outcome == "decompressed":
            state.remove(key)
        return TargetResult(Path("C:\\Apps\\Old"), decompress_outcome, after=3 * GB)

    def check_folder(folder: Path, taken: list[Path]) -> Text | None:
        return TAKEN if folder.name == "坏" or folder in taken else None

    return CompressServices(
        programs=lambda: [Path("C:\\Program Files\\Tool")],
        games=lambda: [steam.SteamGame(70, "G", Path("E:\\G"), Path("E:\\"), 20 * GB, None)],
        state=lambda: state,
        compress_all=compress_all,
        decompress=decompress,
        check_folder=check_folder,
    )


def page_for(qtbot: QtBot, tmp_path: Path, runs: list[str] | None = None, **kw: Any) -> Any:
    page = CompressPage("zh", services(tmp_path, runs if runs is not None else [], **kw))
    qtbot.addWidget(page)
    page.reload()
    return page


def test_lists_everything_and_says_what_one_click_does(qtbot: QtBot, tmp_path: Path) -> None:
    page = page_for(qtbot, tmp_path)
    text = page.visible_text()
    assert "Tool" in text and "C:\\Program Files\\Tool" in text and "G" in text
    assert "C:\\Apps\\Old" in text and "6.0 G" in text  # saved by the earlier compression
    assert "会压缩 1 个软件、1 款游戏、0 个你添加的文件夹；白名单里的 0 项不动" in text
    assert page.start_button.text() == "一键压缩"


def test_whitelist_moves_items_out_and_back(qtbot: QtBot, tmp_path: Path) -> None:
    page = page_for(qtbot, tmp_path)
    page.never_buttons["game:70"].click()
    assert Settings.load().overrides["game:70"] == "never"
    assert "game:70" in page.back_buttons and "game:70" not in page.never_buttons
    assert "白名单里的 1 项不动" in page.visible_text()
    page.back_buttons["game:70"].click()
    assert "game:70" not in Settings.load().overrides
    assert "game:70" in page.never_buttons


def test_mode_is_chosen_once_for_everything(qtbot: QtBot, tmp_path: Path) -> None:
    page = page_for(qtbot, tmp_path)
    assert page.faster.isChecked()
    page.smaller.setChecked(True)
    assert Settings.load().mode == "smaller"


def test_one_click_runs_in_background_and_shows_lines(qtbot: QtBot, tmp_path: Path) -> None:
    runs: list[str] = []
    page = page_for(qtbot, tmp_path, runs)
    assert not page.log.isVisibleTo(page)
    page.start_button.click()
    qtbot.waitUntil(lambda: "G: 已压缩" in page.log.toPlainText(), timeout=5000)
    assert runs == ["compress"] and page.start_button.isEnabled()
    assert page.log.isVisibleTo(page)


def test_add_several_folders_at_once_and_refusals_are_explained(
    qtbot: QtBot, tmp_path: Path
) -> None:
    page = page_for(qtbot, tmp_path)
    page.pick_folders = lambda parent, lang: [Path("D:\\资料"), Path("D:\\素材"), Path("D:\\坏")]
    page.add_button.click()
    assert Settings.load().extra_folders == ["D:\\资料", "D:\\素材"]
    text = page.visible_text()
    assert "已添加 2 个文件夹" in text and "D:\\坏" in text and "已经在压缩列表里" in text
    assert "folder:D:\\资料" in page.never_buttons
    assert "2 个你添加的文件夹" in text
    page.remove_buttons["folder:D:\\资料"].click()
    assert Settings.load().extra_folders == ["D:\\素材"]


def test_added_folder_can_go_on_the_whitelist(qtbot: QtBot, tmp_path: Path) -> None:
    page = page_for(qtbot, tmp_path)
    page.pick_folders = lambda parent, lang: [Path("D:\\资料")]
    page.add_button.click()
    page.never_buttons["folder:D:\\资料"].click()
    assert Settings.load().overrides["folder:D:\\资料"] == "never"
    assert "folder:D:\\资料" in page.back_buttons


def test_decompress_partial_keeps_row_and_says_so(qtbot: QtBot, tmp_path: Path) -> None:
    runs: list[str] = []
    page = page_for(qtbot, tmp_path, runs, decompress_outcome="partial")
    page.decompress_buttons[OLD].click()
    qtbot.waitUntil(lambda: "部分文件没能解压" in page.log.toPlainText(), timeout=5000)
    assert runs == [f"decompress {OLD}"] and OLD in page.decompress_buttons
    assert "正在解压" in page.log.toPlainText()  # progress lines are shown


def test_decompress_done_removes_row(qtbot: QtBot, tmp_path: Path) -> None:
    page = page_for(qtbot, tmp_path)
    page.decompress_buttons[OLD].click()
    qtbot.waitUntil(lambda: OLD not in page.decompress_buttons, timeout=5000)


def test_no_space_to_decompress_asks_to_delete_something(qtbot: QtBot, tmp_path: Path) -> None:
    page = page_for(qtbot, tmp_path, decompress_outcome="no_space")
    page.decompress_buttons[OLD].click()
    qtbot.waitUntil(lambda: "空间不够解压" in page.visible_text(), timeout=5000)
    assert "还差 3.0 G" in page.visible_text() and page.clean_button.isVisibleTo(page)
    with qtbot.waitSignal(page.clean_requested, timeout=1000):
        page.clean_button.click()


def test_folder_dialog_can_pick_several_folders(qtbot: QtBot, tmp_path: Path) -> None:
    from PySide6.QtCore import QItemSelectionModel
    from PySide6.QtWidgets import QListView

    from cryospace.gui.pages.compress import chosen_folders, folder_dialog

    for name in ("资料", "素材", "旧项目"):
        (tmp_path / name).mkdir()
    dialog = folder_dialog(None, "zh")
    qtbot.addWidget(dialog)
    dialog.setDirectory(str(tmp_path))
    view = next(v for v in dialog.findChildren(QListView) if v.objectName() == "listView")
    qtbot.waitUntil(lambda: view.model().rowCount(view.rootIndex()) == 3, timeout=5000)
    select = view.selectionModel()
    for row in (0, 1):
        index = view.model().index(row, 0, view.rootIndex())
        select.select(index, QItemSelectionModel.SelectionFlag.Select)
    picked = {p.name for p in chosen_folders(dialog)}
    assert len(picked) == 2 and picked <= {"资料", "素材", "旧项目"}


def test_ctrl_clicking_two_folders_and_choosing_returns_both(qtbot: QtBot, tmp_path: Path) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QDialogButtonBox, QListView

    from cryospace.gui.pages.compress import chosen_folders, folder_dialog

    for name in ("资料", "素材", "旧项目"):
        (tmp_path / name).mkdir()
    dialog = folder_dialog(None, "zh")
    qtbot.addWidget(dialog)
    dialog.setDirectory(str(tmp_path))
    dialog.show()
    view = next(v for v in dialog.findChildren(QListView) if v.objectName() == "listView")
    qtbot.waitUntil(lambda: view.model().rowCount(view.rootIndex()) == 3, timeout=5000)
    for row in (0, 2):
        rect = view.visualRect(view.model().index(row, 0, view.rootIndex()))
        QTest.mouseClick(
            view.viewport(),
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.ControlModifier,
            rect.center(),
        )
    box = dialog.findChild(QDialogButtonBox)
    assert box is not None
    with qtbot.waitSignal(dialog.accepted, timeout=2000):
        box.button(QDialogButtonBox.StandardButton.Open).click()
    assert len(chosen_folders(dialog)) == 2
