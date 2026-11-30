from __future__ import annotations

from typing import Any

from conftest import MakeCtx
from pytestqt.qtbot import QtBot
from test_shell import AutoDialog, _ready, flow_engine

from cryospace.gui.dialogs.make_room import MakeRoomDialog
from cryospace.gui.shell import Shell

GB = 1_000_000_000


def test_size_needs_no_lookup(qtbot: QtBot) -> None:
    looked: list[str] = []

    def lookup(text: str) -> tuple[str, int] | None:
        looked.append(text)
        return None

    dialog = MakeRoomDialog("zh", lookup)
    qtbot.addWidget(dialog)
    dialog.input.setText("130G")
    dialog.find_button.click()
    qtbot.waitUntil(lambda: dialog.value is not None, timeout=3000)
    assert dialog.value == ("130G", 130 * GB) and looked == []


def test_store_lookup_in_background(qtbot: QtBot) -> None:
    dialog = MakeRoomDialog("zh", lambda text: ("黑神话：悟空", 130 * GB))
    qtbot.addWidget(dialog)
    dialog.input.setText("https://store.steampowered.com/app/2358720/")
    dialog.find_button.click()
    qtbot.waitUntil(lambda: dialog.value is not None, timeout=3000)
    assert dialog.value == ("黑神话：悟空", 130 * GB)
    assert "130.0 G" in dialog.status.text()


def test_lookup_failure_offers_size_box(qtbot: QtBot) -> None:
    dialog = MakeRoomDialog("zh", lambda text: None)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.input.setText("999")
    dialog.find_button.click()
    qtbot.waitUntil(dialog.size_box.isVisible, timeout=3000)
    assert dialog.value is None and not dialog.ok_button.isEnabled()
    dialog.size_box.setValue(25)
    assert dialog.value == ("999", 25 * GB) and dialog.ok_button.isEnabled()


class AutoMakeRoom:
    def __init__(self, lang: str, lookup: Any) -> None:
        self.value = ("G", 30 * GB)

    def exec(self) -> int:
        return 1


def test_shell_make_room_opens_checklist_with_gap(qtbot: QtBot, make_ctx: MakeCtx) -> None:
    shell = Shell("zh", flow_engine(make_ctx, []))
    shell.confirm_factory = AutoDialog
    shell.make_room_factory = AutoMakeRoom
    _ready(qtbot, shell)
    shell.home.make_room_button.click()
    assert shell.window.current_name() == "checklist"
    # free 27 G, need 30 G × 1.1 = 33 G → gap 6 G; the defaults (34 G) cover it
    assert "已经够了" in shell.checklist.summary.text()
    assert "《G》" in shell.window.title.text()


def test_shell_make_room_when_it_already_fits(qtbot: QtBot, make_ctx: MakeCtx) -> None:
    shell = Shell("zh", flow_engine(make_ctx, []))
    shown: list[str] = []
    shell.show_info = shown.append

    class Small(AutoMakeRoom):
        def __init__(self, lang: str, lookup: Any) -> None:
            self.value = ("Tiny", 1 * GB)

    shell.make_room_factory = Small
    _ready(qtbot, shell)
    shell.home.make_room_button.click()
    assert shell.window.current_name() == "home"
    assert shown and "装得下" in shown[0]
