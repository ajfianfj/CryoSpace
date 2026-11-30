from __future__ import annotations

from typing import Any

import pytest
from pytestqt.qtbot import QtBot

from cryospace.gui.dialogs.onboarding import OnboardingDialog
from cryospace.gui.pages.emergency import EmergencyPage
from cryospace.gui.pages.settings import ProtectionServices, SettingsPage
from cryospace.settings import Settings


def protection(log: list[str], daily: bool = False) -> ProtectionServices:
    state = {"daily": daily}

    def turn_on() -> bool:
        log.append("on")
        state["daily"] = True
        return True

    def turn_off() -> None:
        log.append("off")
        state["daily"] = False

    def undo(item_id: str) -> bool:
        log.append(f"undo {item_id}")
        return True

    return ProtectionServices(
        daily_on=lambda: state["daily"],
        emergency_in_place=lambda: True,
        turn_on=turn_on,
        turn_off=turn_off,
        undoable=lambda: [("hiberfil-reduced", "缩小休眠文件")],
        undo=undo,
    )


def test_settings_save_mode_language_and_margin(qtbot: QtBot) -> None:
    page = SettingsPage("zh", protection([]))
    qtbot.addWidget(page)
    page.reload()
    page.mode_box.setCurrentIndex(page.mode_box.findData("smaller"))
    page.language_box.setCurrentIndex(page.language_box.findData("en"))
    page.margin_box.setChecked(False)
    s = Settings.load()
    assert (s.mode, s.language, s.rebound_margin) == ("smaller", "en", False)


def test_protection_toggle_and_status(qtbot: QtBot) -> None:
    log: list[str] = []
    page = SettingsPage("zh", protection(log))
    qtbot.addWidget(page)
    page.reload()
    assert "未开启" in page.protection_label.text()
    page.protect_button.click()
    qtbot.waitUntil(lambda: "已开启" in page.protection_label.text(), timeout=3000)
    assert log == ["on"] and page.protect_status.text() == ""
    page.protect_button.click()
    qtbot.waitUntil(lambda: log == ["on", "off"], timeout=3000)
    qtbot.waitUntil(lambda: "未开启" in page.protection_label.text(), timeout=3000)
    assert "救急空间" in page.visible_text()


def test_undo_list(qtbot: QtBot) -> None:
    log: list[str] = []
    page = SettingsPage("zh", protection(log))
    qtbot.addWidget(page)
    page.reload()
    page.undo_buttons["hiberfil-reduced"].click()
    qtbot.waitUntil(lambda: "undo hiberfil-reduced" in log, timeout=3000)


def test_onboarding_saves_mode_and_protection_answer(qtbot: QtBot) -> None:
    log: list[str] = []
    dialog = OnboardingDialog("zh", protection(log))
    qtbot.addWidget(dialog)
    dialog.smaller.setChecked(True)
    dialog.protect_box.setChecked(True)
    dialog.finish()
    s = Settings.load()
    assert s.mode == "smaller" and s.onboarded and s.protect_asked
    assert log == ["on"]


def test_onboarding_default_is_faster_and_no_task(qtbot: QtBot) -> None:
    log: list[str] = []
    dialog = OnboardingDialog("zh", protection(log))
    qtbot.addWidget(dialog)
    assert dialog.faster.isChecked() and not dialog.protect_box.isChecked()
    dialog.finish()
    assert Settings.load().mode == "faster" and log == []


@pytest.mark.parametrize("lang", ["zh", "en"])
def test_emergency_steps_in_order(qtbot: QtBot, lang: str) -> None:
    calls: list[str] = []

    def step(name: str) -> Any:
        def run(progress: Any) -> str:
            calls.append(name)
            return name

        return run

    page = EmergencyPage(lang, steps=[step(f"s{i}") for i in range(1, 6)])
    qtbot.addWidget(page)
    page.run_all_button.click()
    qtbot.waitUntil(lambda: len(calls) == 5, timeout=5000)
    assert calls == ["s1", "s2", "s3", "s4", "s5"]
