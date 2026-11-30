from __future__ import annotations

from conftest import MakeCtx
from pytestqt.qtbot import QtBot
from test_home import _report

from cryospace.gui.engine import Engine
from cryospace.gui.shell import Shell
from cryospace.model import ScanContext
from cryospace.scanner import ScanReport

GB = 1_000_000_000


def fake_engine(make_ctx: MakeCtx, scanned: list[str]) -> Engine:
    def scan(drive: str) -> tuple[ScanContext, ScanReport]:
        scanned.append(drive)
        return make_ctx(drive=drive), _report(make_ctx)

    return Engine(
        scan=scan, drives=lambda: ["C", "E"], system_free=lambda: 50 * GB, default_drive=lambda: "C"
    )


def test_start_scans_default_drive_and_fills_home(qtbot: QtBot, make_ctx: MakeCtx) -> None:
    scanned: list[str] = []
    shell = Shell("zh", fake_engine(make_ctx, scanned))
    qtbot.addWidget(shell.window)
    shell.start()
    qtbot.waitUntil(lambda: shell.report is not None, timeout=5000)
    assert scanned == ["C"]
    assert "还能再装约" in shell.home.visible_text()


def test_changing_drive_rescans(qtbot: QtBot, make_ctx: MakeCtx) -> None:
    scanned: list[str] = []
    shell = Shell("zh", fake_engine(make_ctx, scanned))
    qtbot.addWidget(shell.window)
    shell.start()
    qtbot.waitUntil(lambda: shell.report is not None, timeout=5000)
    shell.home.drive_changed.emit("E")
    qtbot.waitUntil(lambda: scanned == ["C", "E"], timeout=5000)


def test_scan_failure_is_shown_not_raised(qtbot: QtBot, make_ctx: MakeCtx) -> None:
    def broken(drive: str) -> tuple[ScanContext, ScanReport]:
        raise OSError("disk went away")

    engine = Engine(
        scan=broken, drives=lambda: ["C"], system_free=lambda: GB, default_drive=lambda: "C"
    )
    shell = Shell("zh", engine)
    qtbot.addWidget(shell.window)
    shell.start()
    qtbot.waitUntil(lambda: "disk went away" in shell.home.progress_label.text(), timeout=5000)
    assert shell.home.free_up_button.isEnabled()
