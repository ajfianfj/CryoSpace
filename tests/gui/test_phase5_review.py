"""Regression tests for the phase-5 final review."""

from __future__ import annotations

from typing import Any

from conftest import MakeCtx
from PySide6.QtCore import QEvent
from PySide6.QtGui import QCloseEvent
from pytestqt.qtbot import QtBot
from test_checklist_page import ITEMS
from test_shell import AutoDialog, _ready, flow_engine

from cryospace.clean.actions import Outcome
from cryospace.gui import theme, worker
from cryospace.gui.dialogs.confirm import ConfirmDialog
from cryospace.gui.shell import Shell
from cryospace.steam_cloud import CloudStatus

GB = 1_000_000_000


def _slow_engine(make_ctx: MakeCtx, started: list[str], release: list[bool]) -> Any:
    engine = flow_engine(make_ctx, [])
    real_clean = engine.clean

    def slow(*args: Any) -> Any:
        started.append("clean")
        import time

        while not release:
            time.sleep(0.01)
        return real_clean(*args)

    engine.clean = slow
    return engine


# I1 — only one clean / compression at a time -----------------------------------------


def test_second_clean_refused_while_one_runs(qtbot: QtBot, make_ctx: MakeCtx) -> None:
    started: list[str] = []
    release: list[bool] = []
    shell = Shell("zh", _slow_engine(make_ctx, started, release))
    shell.confirm_factory = AutoDialog
    told: list[str] = []
    shell.show_info = told.append
    _ready(qtbot, shell)
    shell.home.free_up_button.click()
    shell.checklist.run_button.click()
    qtbot.waitUntil(lambda: started == ["clean"], timeout=3000)
    shell.checklist.boxes["user-temp"].setChecked(False)
    shell.checklist.boxes["user-temp"].setChecked(True)
    assert not shell.checklist.run_button.isEnabled()  # ticking can't re-enable it
    shell.start_clean(["user-temp"])  # even a direct call is refused
    qtbot.wait(100)
    assert started == ["clean"] and told
    release.append(True)
    qtbot.waitUntil(lambda: shell.window.current_name() == "result", timeout=3000)
    assert not worker.exclusive_running()


def test_compress_start_refused_while_a_clean_runs(
    qtbot: QtBot, make_ctx: MakeCtx, tmp_path: Any
) -> None:
    from test_compress_page import services

    runs: list[str] = []
    assert worker.begin_exclusive()
    try:
        from cryospace.gui.pages.compress import CompressPage

        page = CompressPage("zh", services(tmp_path, runs))
        qtbot.addWidget(page)
        page.reload()
        assert not page.start_button.isEnabled()
        page.start()
        qtbot.wait(100)
        assert runs == []
    finally:
        worker.end_exclusive()


# I2 — closing during a clean is refused ---------------------------------------------


def test_close_refused_during_clean(qtbot: QtBot, make_ctx: MakeCtx) -> None:
    shell = Shell("zh", flow_engine(make_ctx, []))
    qtbot.addWidget(shell.window)
    shown: list[str] = []
    shell.window.tell = shown.append  # type: ignore[method-assign,assignment]
    assert worker.begin_exclusive()
    try:
        event = QCloseEvent()
        shell.window.closeEvent(event)
        assert not event.isAccepted() and shown
    finally:
        worker.end_exclusive()
    event = QCloseEvent()
    shell.window.closeEvent(event)
    assert event.isAccepted() or event.type() == QEvent.Type.Close


# I3 — permanent items are named in the confirmation ---------------------------------


def test_confirm_names_each_permanent_item(qtbot: QtBot) -> None:
    dialog = ConfirmDialog([ITEMS[0], ITEMS[3]], {}, "zh")
    qtbot.addWidget(dialog)
    from PySide6.QtWidgets import QLabel

    labels = "\n".join(w.text() for w in dialog.findChildren(QLabel))
    assert "以下项目永久无法撤销" in labels
    assert "标题restore-points  10.0 G  [永久]" in labels
    assert "标题user-temp" in labels and "标题user-temp  30.0 G  [永久]" not in labels


def test_save_ack_is_styled_as_warning(qtbot: QtBot) -> None:
    dialog = ConfirmDialog([ITEMS[4]], {"uninstall-70": CloudStatus.NONE}, "zh")
    qtbot.addWidget(dialog)
    assert "QCheckBox#badge" in theme.stylesheet(False)
    assert dialog.save_acks["uninstall-70"].objectName() == "badge"


# I4 — the emergency space is created at GUI start -----------------------------------


def test_build_creates_emergency_space(qtbot: QtBot, monkeypatch: Any) -> None:
    from cryospace.guard import emergency
    from cryospace.gui import shell as shell_module

    made: list[int] = []

    def ensure(path: object = None, free: object = None) -> bool:
        made.append(1)
        return True

    monkeypatch.setattr(emergency, "ensure_emergency_file", ensure)
    monkeypatch.setattr(shell_module.Shell, "start", lambda self: None)
    window = shell_module.build("zh", onboard=False)
    qtbot.addWidget(window)
    assert made == [1]


# I5 — dark theme: logs and tabs readable, contrast --------------------------------------


def _contrast(fg: str, bg: str) -> float:
    def lum(h: str) -> float:
        rgb = [int(h[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

    a, b = sorted((lum(fg), lum(bg)), reverse=True)
    return (a + 0.05) / (b + 0.05)


def test_dark_theme_styles_text_boxes_and_tabs() -> None:
    dark = theme.stylesheet(True)
    assert "QPlainTextEdit" in dark and "QTabBar::tab {" in dark and "QAbstractItemView" in dark


def test_primary_buttons_meet_contrast() -> None:
    for pal in (theme.LIGHT, theme.DARK):
        assert _contrast(pal["on_primary"], pal["primary"]) >= 4.5
        assert _contrast(pal["disabled_text"], pal["border"]) >= 4.5


# I6 — failed backups are reported -----------------------------------------------------


def test_failed_backup_is_reported_not_silently_dropped(
    monkeypatch: Any, make_ctx: MakeCtx
) -> None:
    from test_checklist_page import _report

    from cryospace import cli
    from cryospace.gui import engine as engine_module

    monkeypatch.setattr(cli, "_backup", lambda report, ctx, ids, lang: set(ids))
    run = engine_module._clean(
        _report(make_ctx), make_ctx(), ["uninstall-70"], ["uninstall-70"], lambda t: None
    )
    [result] = run.results
    assert result.item_id == "uninstall-70" and result.outcome is Outcome.SKIPPED
    assert result.message is not None and "备份" in result.message.zh


# Upgraded minors ------------------------------------------------------------------------


def test_undo_failure_is_told(qtbot: QtBot) -> None:
    from test_settings_gui import protection

    from cryospace.gui.pages.settings import SettingsPage

    services = protection([])
    services.undo = lambda item_id: False
    page = SettingsPage("zh", services)
    qtbot.addWidget(page)
    page.reload()
    page.undo_buttons["hiberfil-reduced"].click()
    qtbot.waitUntil(lambda: "没有撤销成功" in page.visible_text(), timeout=3000)


def test_emergency_checklist_uses_a_fresh_system_drive_scan(
    qtbot: QtBot, make_ctx: MakeCtx
) -> None:
    scanned: list[str] = []
    engine = flow_engine(make_ctx, [])
    real_scan = engine.scan

    def scan(drive: str) -> Any:
        scanned.append(drive)
        return real_scan(drive)

    engine.scan = scan
    engine.system_free = lambda: 100
    shell = Shell("zh", engine)
    shell.emergency_steps = [lambda progress: "s"] * 5
    _ready(qtbot, shell)
    shell.scan("E")
    qtbot.waitUntil(lambda: scanned[-1] == "E" and shell.drive == "E", timeout=3000)
    shell.open_emergency()
    shell.window.page("emergency").run_all_button.click()  # type: ignore[attr-defined]
    qtbot.waitUntil(lambda: shell.window.current_name() == "checklist", timeout=5000)
    assert scanned[-1] == "C"


def test_window_fits_the_screen(qtbot: QtBot) -> None:
    from cryospace.gui.main_window import MainWindow

    window = MainWindow("zh")
    qtbot.addWidget(window)
    screen = window.screen().availableGeometry()
    assert window.height() <= screen.height() and window.width() <= screen.width()
