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


# --- the free-up flow ------------------------------------------------------------------

from collections.abc import Callable  # noqa: E402
from typing import Any  # noqa: E402

from cryospace.clean.actions import ActionResult, Outcome  # noqa: E402
from cryospace.clean.executor import RunResult  # noqa: E402
from cryospace.model import Text  # noqa: E402


class AutoDialog:
    """Stands in for ConfirmDialog: accepts or rejects without a user."""

    accept = True

    def __init__(self, items: Any, statuses: Any, lang: str) -> None:
        self.items = items

    def exec(self) -> int:
        return 1 if AutoDialog.accept else 0

    def backups(self) -> list[str]:
        return []


def flow_engine(make_ctx: MakeCtx, cleaned: list[list[str]]) -> Engine:
    engine = fake_engine(make_ctx, [])

    def clean(
        report: Any,
        ctx: Any,
        selected: list[str],
        backups: list[str],
        wait_user: Callable[[Text], None],
    ) -> RunResult:
        cleaned.append(list(selected))
        return RunResult(
            "C",
            [ActionResult(i, Outcome.DONE, GB) for i in selected],
            {"C": 27 * GB},
            {"C": 29 * GB},
            False,
        )

    engine.clean = clean
    engine.cloud_statuses = lambda report, ctx: {}
    return engine


def _ready(qtbot: QtBot, shell: Shell) -> None:
    qtbot.addWidget(shell.window)
    shell.start()
    qtbot.waitUntil(lambda: shell.report is not None, timeout=5000)


def test_free_up_confirm_run_result(qtbot: QtBot, make_ctx: MakeCtx) -> None:
    cleaned: list[list[str]] = []
    shell = Shell("zh", flow_engine(make_ctx, cleaned))
    shell.confirm_factory = AutoDialog
    _ready(qtbot, shell)
    shell.home.free_up_button.click()
    assert shell.window.current_name() == "checklist"
    AutoDialog.accept = True
    shell.checklist.run_button.click()
    qtbot.waitUntil(lambda: shell.window.current_name() == "result", timeout=5000)
    assert cleaned == [["user-temp", "pip-cache"]]
    assert "实际腾出 2.0 G" in shell.result.visible_text()


def test_cancel_in_confirm_runs_nothing(qtbot: QtBot, make_ctx: MakeCtx) -> None:
    cleaned: list[list[str]] = []
    shell = Shell("zh", flow_engine(make_ctx, cleaned))
    shell.confirm_factory = AutoDialog
    _ready(qtbot, shell)
    shell.home.free_up_button.click()
    AutoDialog.accept = False
    shell.checklist.run_button.click()
    qtbot.wait(200)
    assert cleaned == [] and shell.window.current_name() == "checklist"
    AutoDialog.accept = True


def test_clean_failure_is_shown(qtbot: QtBot, make_ctx: MakeCtx) -> None:
    engine = flow_engine(make_ctx, [])

    def broken(*a: Any) -> RunResult:
        raise OSError("disk full")

    engine.clean = broken
    shell = Shell("zh", engine)
    shell.confirm_factory = AutoDialog
    shown: list[str] = []
    shell.show_error = shown.append
    _ready(qtbot, shell)
    shell.home.free_up_button.click()
    shell.checklist.run_button.click()
    qtbot.waitUntil(lambda: bool(shown), timeout=5000)
    assert "disk full" in shown[0]
    assert shell.checklist.run_button.isEnabled()


def test_home_compress_button_opens_compress_page(
    qtbot: QtBot, make_ctx: MakeCtx, tmp_path: Any
) -> None:
    from test_compress_page import services

    shell = Shell("zh", flow_engine(make_ctx, []))
    shell.compress_services = services(tmp_path, [])
    _ready(qtbot, shell)
    shell.home.compress_button.click()
    assert shell.window.current_name() == "compress"
    assert r"C:\Program Files\Tool" in shell.window.page("compress").visible_text()  # type: ignore[attr-defined]
