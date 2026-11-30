"""Regression tests for the minors deferred at the phase-5 review."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest
from conftest import MakeCtx
from pytestqt.qtbot import QtBot
from test_checklist_page import _report
from test_settings_gui import protection
from test_shell import _ready, flow_engine

from cryospace.gui import app, worker
from cryospace.gui.main_window import MainWindow
from cryospace.gui.pages.settings import SettingsPage
from cryospace.gui.shell import Shell
from cryospace.settings import Settings

GB = 1_000_000_000


# 1 — the language chosen in Settings wins over the Windows language ---------------------


def test_store_lookup_uses_the_chosen_language(monkeypatch: pytest.MonkeyPatch) -> None:
    from cryospace import cli, store
    from cryospace.gui import engine

    settings = Settings.load()
    settings.language = "en"
    settings.save()
    monkeypatch.setattr(cli, "default_lang", lambda: "zh")
    monkeypatch.setattr(
        store, "fetch_requirement", lambda app_id: store.StoreInfo("中文名", "English Name", 5)
    )
    assert engine._lookup("730") == ("English Name", 5)
    assert engine.app_language() == "en"


# 2 — the smoke test never waits for a person ------------------------------------------


def test_smoke_test_never_asks_before_closing(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[bool] = []

    def ask(self: MainWindow) -> bool:
        asked.append(True)
        return False  # a person who never answers "yes"

    monkeypatch.setattr(MainWindow, "ask_close", ask)
    monkeypatch.setattr(worker, "busy", lambda: True)  # a scan is still running
    monkeypatch.setattr(app, "build_window", lambda lang, onboard=True: MainWindow(lang=lang))
    assert app.run(["--smoke-test"]) == 0
    assert asked == []


# 3 — a crash in a hidden command is written to a log, not shown in a dialog ------------


def test_hidden_command_crash_is_logged(monkeypatch: pytest.MonkeyPatch) -> None:
    import os

    from cryospace import cli

    def boom(argv: Any) -> int:
        raise RuntimeError("plan exploded")

    monkeypatch.setattr(cli, "main", boom)
    assert app.run(["_execute-plan", "a", "b", "c"]) == 1
    log = Path(os.environ["LOCALAPPDATA"]) / "CryoSpace" / "crash.log"
    text = log.read_text(encoding="utf-8")
    assert "_execute-plan" in text and "RuntimeError: plan exploded" in text


# 6 — a language change says it needs a restart ------------------------------------------


def test_language_change_says_restart(qtbot: QtBot, monkeypatch: pytest.MonkeyPatch) -> None:
    from cryospace import cli

    monkeypatch.setattr(cli, "default_lang", lambda: "zh")  # Windows shows Chinese
    page = SettingsPage("zh", protection([]))
    qtbot.addWidget(page)
    page.reload()
    assert "重新打开" not in page.visible_text()
    page.language_box.setCurrentIndex(page.language_box.findData("en"))
    assert "重新打开" in page.visible_text()
    page.language_box.setCurrentIndex(page.language_box.findData("auto"))
    assert "重新打开" not in page.visible_text()  # back to what is shown now


# 7 — Steam not found is said on the home page --------------------------------------------


def test_home_says_when_steam_is_missing(qtbot: QtBot, make_ctx: MakeCtx) -> None:
    from cryospace.gui.pages.home import HomePage

    page = HomePage("zh")
    qtbot.addWidget(page)
    page.show_report(_report(make_ctx), drives=["C"], system_free=27 * GB, steam_found=True)
    assert "没有找到 Steam" not in page.visible_text()
    page.show_report(_report(make_ctx), drives=["C"], system_free=27 * GB, steam_found=False)
    assert "没有找到 Steam" in page.visible_text()


def test_shell_passes_steam_missing_to_home(qtbot: QtBot, make_ctx: MakeCtx) -> None:
    shell = Shell("zh", flow_engine(make_ctx, []))  # its scans have no Steam root
    _ready(qtbot, shell)
    assert "没有找到 Steam" in shell.home.visible_text()


# 8 — turning on the daily check runs in the background and says when it failed ---------


def test_turn_on_runs_in_background_and_failure_is_told(qtbot: QtBot) -> None:
    threads: list[threading.Thread] = []
    services = protection([])

    def failing_turn_on() -> bool:
        threads.append(threading.current_thread())
        return False

    services.turn_on = failing_turn_on
    page = SettingsPage("zh", services)
    qtbot.addWidget(page)
    page.reload()
    page.protect_button.click()
    qtbot.waitUntil(lambda: "没能开启" in page.visible_text(), timeout=3000)
    assert threads and threads[0] is not threading.main_thread()
    assert page.protect_button.isEnabled()


def test_turn_on_error_is_told(qtbot: QtBot) -> None:
    services = protection([])

    def raising() -> bool:
        raise OSError("schtasks missing")

    services.turn_on = raising
    page = SettingsPage("zh", services)
    qtbot.addWidget(page)
    page.reload()
    page.protect_button.click()
    qtbot.waitUntil(lambda: "没能开启" in page.visible_text(), timeout=3000)


def test_onboarding_tells_when_turn_on_failed(qtbot: QtBot) -> None:
    from cryospace.gui.dialogs.onboarding import OnboardingDialog

    services = protection([])
    services.turn_on = lambda: False
    dialog = OnboardingDialog("zh", services)
    qtbot.addWidget(dialog)
    dialog.protect_box.setChecked(True)
    dialog.finish()
    assert dialog.result() != 1 and "没能开启" in dialog.status.text()
    assert not dialog.protect_box.isChecked()
    dialog.finish()  # second click goes on without the check
    assert dialog.result() == 1
