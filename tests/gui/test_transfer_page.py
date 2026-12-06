"""The "move to another drive" page: readable at a glance, nothing hidden."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from conftest import MakeCtx
from pytestqt.qtbot import QtBot
from test_shell import fake_engine

from cryospace.gui.pages.transfer import TransferPage, TransferServices
from cryospace.gui.shell import Shell
from cryospace.transfer import candidates as c
from cryospace.transfer.mover import Entry

GB = 1_000_000_000
NOW = datetime(2026, 12, 6, tzinfo=UTC)

ROWS = [
    c.Candidate(Path("C:\\Users\\me\\Downloads"), "下载（Downloads）", "personal", 6 * GB),
    c.Candidate(Path("C:\\Program Files\\Tool"), "Tool", "program", 2 * GB, None, True),
    c.Candidate(Path("C:\\Data"), "Data", "other", 1 * GB),
    c.Candidate(Path("C:\\Program Files\\Guard"), "Guard", "program", 0, c.SERVICE),
    c.Candidate(Path("C:\\Steam"), "Steam", "other", 0, c.STEAM),
]
MOVED = [Entry("C:\\Games\\Old", "E:\\CryoSpace Moved\\C\\Games\\Old", 3 * GB, "moved", NOW)]


class Fake:
    def __init__(self, targets: list[tuple[str, int]] | None = None) -> None:
        self.targets = [("F", 250 * GB), ("E", 8 * GB)] if targets is None else targets
        self.calls: list[Any] = []
        self.moved = list(MOVED)

    def services(self) -> TransferServices:
        def move(paths: list[Path], target: str, progress: Any) -> list[str]:
            self.calls.append(("move", paths, target))
            progress("Data：正在复制……")
            return [f"{p.name}：已搬走" for p in paths]

        def move_back(src: Path, progress: Any) -> str:
            self.calls.append(("back", src))
            self.moved = []
            return f"{src.name}：已搬回来"

        def check(folder: Path) -> c.Candidate:
            if folder.name == "坏":
                return c.Candidate(folder, folder.name, "added", 0, c.APPDATA)
            return c.Candidate(folder, folder.name, "added", 4 * GB)

        return TransferServices(
            scan=lambda drive, progress: list(ROWS),
            targets=lambda drive: self.targets,
            moved=lambda drive: self.moved,
            move=move,
            move_back=move_back,
            check=check,
        )


def _page(qtbot: QtBot, fake: Fake | None = None) -> tuple[TransferPage, Fake]:
    fake = fake or Fake()
    page = TransferPage("zh", "C", fake.services())
    qtbot.addWidget(page)
    page.show()
    page.reload()
    qtbot.waitUntil(lambda: page.tabs.count() == 3, timeout=5000)
    return page, fake


def test_page_says_what_it_does_and_lists_everything(qtbot: QtBot) -> None:
    page, _fake = _page(qtbot)
    text = page.visible_text()
    assert "把 C 盘的东西搬到" in text
    assert "软件照常打开" in text and "确认一模一样才从这个盘删掉" in text
    assert [page.tabs.tabText(i) for i in range(3)] == [
        "可以搬的 (3)",
        "已经搬走的 (1)",
        "不能搬的 (2)",
    ]
    assert [page.target_box.itemText(i) for i in range(2)] == [
        "F 盘（剩 250.0 G）",
        "E 盘（剩 8.0 G）",
    ]
    for wanted in ("软件", "个人文件夹", "C 盘上的其他文件夹", "下载（Downloads）", "6.0 G"):
        assert wanted in text
    assert "需要管理员授权" in text  # the program in Program Files
    assert "后台服务" in text and "Steam 游戏库" in text  # reasons for what can't be moved
    assert "E:\\CryoSpace Moved\\C\\Games\\Old" in text


def test_nothing_is_ticked_until_the_person_ticks_it(qtbot: QtBot) -> None:
    page, _fake = _page(qtbot)
    assert page.ticked() == [] and not page.start_button.isEnabled()
    assert page.summary.text() == "在上面勾选要搬的东西。"
    page.boxes["C:\\Users\\me\\Downloads"].setChecked(True)
    page.boxes["C:\\Data"].setChecked(True)
    assert page.summary.text() == ("已选 2 项，共 7.0 G。搬完后 C 盘多出 7.0 G，F 盘还剩 243.0 G。")
    assert page.start_button.isEnabled()


def test_too_much_for_the_chosen_drive_is_said_and_blocked(qtbot: QtBot) -> None:
    page, _fake = _page(qtbot)
    page.boxes["C:\\Users\\me\\Downloads"].setChecked(True)
    page.boxes["C:\\Program Files\\Tool"].setChecked(True)
    page.target_box.setCurrentIndex(1)  # E: has 8 G free, 8 G ticked, 1 G must stay free
    assert "E 盘放不下（还差 1.0 G）" in page.summary.text()
    assert not page.start_button.isEnabled()
    page.target_box.setCurrentIndex(0)
    assert page.start_button.isEnabled()


def test_start_asks_first_then_moves_and_looks_again(qtbot: QtBot) -> None:
    page, fake = _page(qtbot)
    page.boxes["C:\\Data"].setChecked(True)
    asked: list[str] = []

    def say_no(parent: Any, text: str) -> bool:
        asked.append(text)
        return False

    page.confirm = say_no
    page.start_button.click()
    assert "要把这 1 项（共 1.0 G）从 C 盘搬到 F 盘吗" in asked[0] and fake.calls == []

    page.confirm = lambda parent, text: True
    page.start_button.click()
    qtbot.waitUntil(lambda: bool(fake.calls), timeout=5000)
    assert fake.calls == [("move", [Path("C:\\Data")], "F")]
    qtbot.waitUntil(lambda: "Data：已搬走" in page.log.toPlainText(), timeout=5000)
    qtbot.waitUntil(lambda: page.add_button.isEnabled(), timeout=5000)
    assert page.ticked() == []  # a fresh list after the move


def test_move_back_button(qtbot: QtBot) -> None:
    page, fake = _page(qtbot)
    page.back_buttons["C:\\Games\\Old"].click()
    qtbot.waitUntil(lambda: bool(fake.calls), timeout=5000)
    assert fake.calls == [("back", Path("C:\\Games\\Old"))]
    qtbot.waitUntil(lambda: page.tabs.tabText(1) == "已经搬走的 (0)", timeout=5000)
    assert "Old：已搬回来" in page.log.toPlainText()


def test_added_folders_are_checked_and_ticked(qtbot: QtBot) -> None:
    page, _fake = _page(qtbot)
    page.boxes["C:\\Data"].setChecked(True)
    page.pick_folders = lambda parent, lang: [Path("C:\\Mine"), Path("C:\\坏"), Path("C:\\Data")]
    page.add_folders()
    assert [x.name for x in page.ticked()] == ["Data", "Mine"]
    assert "你添加的" in page.visible_text() and page.tabs.tabText(0) == "可以搬的 (4)"
    assert page.notice.isVisible() and "没有添加" in page.notice.text()
    assert "C:\\坏" in page.notice.text() and "随时在读写" in page.notice.text()


def test_no_other_drive(qtbot: QtBot) -> None:
    page, _fake = _page(qtbot, Fake(targets=[]))
    page.boxes["C:\\Data"].setChecked(True)
    assert page.summary.text() == "这台电脑没有别的硬盘可以搬过去。"
    assert not page.start_button.isEnabled()


def test_home_button_opens_the_page_for_the_current_drive(qtbot: QtBot, make_ctx: MakeCtx) -> None:
    shell = Shell("zh", fake_engine(make_ctx, []))
    qtbot.addWidget(shell.window)
    shell.transfer_services = Fake().services()
    shell.start()
    qtbot.waitUntil(lambda: shell.report is not None, timeout=5000)
    assert shell.home.transfer_button.text() == "搬到别的盘"
    shell.home.transfer_button.click()
    page = shell.window.stack.currentWidget()
    assert isinstance(page, TransferPage) and page.drive == "C"
    qtbot.waitUntil(lambda: page.tabs.count() == 3, timeout=5000)
