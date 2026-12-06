"""Wires the pages together: scanning, navigation, and the flows started from the home page."""

from __future__ import annotations

import dataclasses
import os
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QMessageBox

from cryospace.clean.executor import RunResult
from cryospace.compress.scope import merge_results
from cryospace.display import gb
from cryospace.gui import strings, worker
from cryospace.gui.dialogs.compress_scope import CompressScopeDialog
from cryospace.gui.dialogs.confirm import ConfirmDialog
from cryospace.gui.dialogs.make_room import MakeRoomDialog
from cryospace.gui.dialogs.onboarding import OnboardingDialog
from cryospace.gui.engine import (
    EmergencyStep,
    Engine,
    real_compress_services,
    real_emergency_steps,
    real_engine,
    real_protection_services,
    real_transfer_services,
)
from cryospace.gui.main_window import MainWindow
from cryospace.gui.pages.checklist import ChecklistPage
from cryospace.gui.pages.compress import CompressPage, CompressServices
from cryospace.gui.pages.emergency import EmergencyPage
from cryospace.gui.pages.home import HomePage
from cryospace.gui.pages.result import ResultPage
from cryospace.gui.pages.settings import ProtectionServices, SettingsPage
from cryospace.gui.pages.transfer import TransferPage, TransferServices
from cryospace.gui.strings import tr
from cryospace.gui.theme import is_dark
from cryospace.gui.worker import run_in_background
from cryospace.make_room import plan_room, target_bytes
from cryospace.model import ScanContext, Text
from cryospace.scanner import ScanReport


class UiBridge(QObject):
    """Lets a background job ask the user something and wait for the answer (used while
    Steam's own uninstall dialog is open)."""

    asked = Signal(str)

    def __init__(self, parent: QObject, lang: str) -> None:
        super().__init__(parent)
        self.lang = lang
        self.asked.connect(self._show, Qt.ConnectionType.BlockingQueuedConnection)

    def wait(self, text: Text) -> None:
        self.asked.emit(text.for_lang(self.lang))  # blocks the worker until answered

    def _show(self, message: str) -> None:
        box = QMessageBox()
        box.setWindowTitle("CryoSpace")
        box.setText(message)
        box.addButton(tr(strings.CONTINUE, self.lang), QMessageBox.ButtonRole.AcceptRole)
        box.exec()


class Shell(QObject):
    def __init__(self, lang: str, engine: Engine | None = None) -> None:
        super().__init__()
        self.lang = lang
        self.engine = engine or real_engine()
        self.window = MainWindow(lang)
        self.ctx: ScanContext | None = None
        self.report: ScanReport | None = None
        self.drive: str | None = None
        self.confirm_factory: Callable[..., Any] = ConfirmDialog
        self.show_error: Callable[[str], None] = self._show_error
        self.show_info: Callable[[str], None] = self._show_info
        self.make_room_factory: Callable[..., Any] = MakeRoomDialog
        self.compress_services: CompressServices | None = None
        self.scope_factory: Callable[..., Any] = CompressScopeDialog
        self.transfer_services: TransferServices | None = None
        self._checklist_after_scan = False
        self._reload_checklist = False
        self.protection_services: ProtectionServices | None = None
        self.emergency_steps: list[EmergencyStep] | None = None
        self.onboarding_factory: Callable[..., Any] = OnboardingDialog
        self.bridge = UiBridge(self, lang)

        self.home = HomePage(lang, dark=is_dark())
        self.checklist = ChecklistPage(lang)
        self.result = ResultPage(lang)
        self.window.add_page("home", self.home)
        self.window.add_page("checklist", self.checklist)
        self.window.add_page("result", self.result)
        self.window.navigate("home")

        self.home.drive_changed.connect(self.scan)
        self.home.rescan_clicked.connect(self.rescan)
        self.home.free_up_clicked.connect(self.open_checklist)
        self.home.make_room_clicked.connect(self.make_room)
        self.home.compress_clicked.connect(self.open_compress)
        self.home.transfer_clicked.connect(self.open_transfer)
        self.home.settings_clicked.connect(self.open_settings)
        self.home.emergency_clicked.connect(self.open_emergency)
        self.checklist.run_requested.connect(self.start_clean)
        self.checklist.scope_requested.connect(self.open_scope)
        self.result.home_clicked.connect(self.back_home)

    # --- scanning ----------------------------------------------------------------------

    def start(self) -> None:
        self.scan(self.engine.default_drive())

    def rescan(self) -> None:
        self.scan(self.drive or self.engine.default_drive())

    def scan(self, drive: str) -> None:
        self.drive = drive
        self.home.set_busy(True, tr(strings.SCANNING, self.lang))

        def job(report: Any) -> tuple[ScanContext, ScanReport, list[str], int]:
            ctx, result = self.engine.scan(drive)
            return ctx, result, self.engine.drives(), self.engine.system_free()

        run_in_background(job, self._scanned, self._scan_failed)

    def _scanned(self, value: tuple[ScanContext, ScanReport, list[str], int]) -> None:
        self.ctx, self.report, drives, system_free = value
        self.home.set_busy(False)
        steam_found = self.ctx.steam_root is not None
        self.home.show_report(self.report, drives, system_free, steam_found)
        if self._reload_checklist:
            self._reload_checklist = False
            self.checklist.reload(self.report)
        if self._checklist_after_scan:
            self._checklist_after_scan = False
            self.open_checklist(preselect=[], title=strings.EMERGENCY_BUTTON)

    def _scan_failed(self, message: str) -> None:
        self.home.set_busy(False)
        if self._reload_checklist and self.report is not None:
            self._reload_checklist = False
            self.checklist.reload(self.report)
        self.home.progress_label.setText(tr(strings.FAILED, self.lang) + message)
        self.home.progress_label.setVisible(True)

    # --- free up: checklist → confirm → run → result ---------------------------------

    def open_checklist(
        self,
        preselect: list[str] | None = None,
        need_bytes: int | None = None,
        recommended: list[str] | None = None,
        title: Text = strings.FREE_UP,
    ) -> None:
        if self.report is None:
            return
        self.checklist.load(self.report, preselect, need_bytes, recommended or [])
        self.window.navigate("checklist", tr(title, self.lang))

    def open_scope(self) -> None:
        """The checklist's "choose what not to compress": afterwards the drive is scanned
        again, because the estimate and the counts depend on the list."""
        if self.drive is None or worker.exclusive_running():
            return
        services = self.compress_services or real_compress_services()
        dialog = self.scope_factory(self.lang, self.drive, services, self.window)
        if dialog.exec() != 1 or not dialog.changed:
            return
        self._reload_checklist = True
        self.checklist.set_rescanning()
        self.scan(self.drive)

    def _protection(self) -> ProtectionServices:
        return self.protection_services or real_protection_services(self.lang)

    def maybe_onboard(self) -> None:
        """First run only: faster/smaller and the daily-check question (spec 6A/6B)."""
        from cryospace.settings import Settings

        if Settings.load().onboarded:
            return
        self.onboarding_factory(self.lang, self._protection()).exec()

    def open_settings(self) -> None:
        page = SettingsPage(self.lang, self._protection())
        self.window.add_page("settings", page)
        page.reload()
        self.window.navigate("settings", tr(strings.SETTINGS, self.lang))

    def open_emergency(self) -> None:
        steps = self.emergency_steps or real_emergency_steps(self.engine, self.lang)
        page = EmergencyPage(self.lang, steps)
        page.finished.connect(self._emergency_finished)
        self.window.add_page("emergency", page)
        self.window.navigate("emergency", tr(strings.EMERGENCY_BUTTON, self.lang))

    def _emergency_finished(self) -> None:
        """Step 4: still short, so the user decides on system items and idle games."""
        from cryospace.guard.emergency import CREATE_ONLY_ABOVE

        if self.engine.system_free() < CREATE_ONLY_ABOVE:
            self._checklist_after_scan = True
            self.scan(os.environ.get("SYSTEMDRIVE", "C:")[:1].upper())

    def open_compress(self) -> None:
        services = self.compress_services or real_compress_services()
        page = CompressPage(self.lang, services)
        page.clean_requested.connect(self.open_checklist)
        self.window.add_page("compress", page)
        page.reload()
        self.window.navigate("compress", tr(strings.COMPRESS, self.lang))

    def open_transfer(self) -> None:
        if self.drive is None:
            return
        services = self.transfer_services or real_transfer_services()
        page = TransferPage(self.lang, self.drive, services)
        self.window.add_page("transfer", page)
        page.reload()
        self.window.navigate("transfer", tr(strings.TRANSFER, self.lang))

    def make_room(self) -> None:
        """spec §4: target = need × 1.1; safe and reversible items pre-ticked, permanent ones
        only recommended (never pre-ticked)."""
        if self.report is None:
            return
        dialog = self.make_room_factory(self.lang, self.engine.lookup)
        if dialog.exec() != 1 or dialog.value is None:
            return
        name, required = dialog.value
        room = plan_room(self.report, target_bytes(required))
        zh = self.lang == "zh"
        if room.gap == 0:
            self.show_info(
                f"《{name}》需要 {gb(required)}，现在就装得下，不用清理。"
                if zh
                else f"{name} needs {gb(required)}; it already fits."
            )
            return
        self.open_checklist(room.suggested, room.gap, room.recommended)
        self.window.title.setText(
            f"为《{name}》腾地方 · 还差 {gb(room.gap)}"
            if zh
            else f"Make room for {name} · {gb(room.gap)} missing"
        )

    def start_clean(self, selected: list[str]) -> None:
        if self.report is None or self.ctx is None or not selected:
            return
        if worker.exclusive_running():
            self.show_info(tr(strings.BUSY, self.lang))
            return
        report, ctx = self.report, self.ctx  # this run keeps its own report
        by_id = {i.id: i for i in report.items}
        items = [by_id[i] for i in selected if i in by_id]
        dialog = self.confirm_factory(items, self.engine.cloud_statuses(report, ctx), self.lang)
        if dialog.exec() != 1:  # QDialog.Accepted
            return
        backups = dialog.backups()
        if not worker.begin_exclusive():
            self.show_info(tr(strings.BUSY, self.lang))
            return
        self.checklist.run_button.setEnabled(False)
        self.home.set_busy(True, tr(strings.WORKING, self.lang))
        self.checklist.summary.setText(tr(strings.WORKING, self.lang))

        def job(progress: Any) -> RunResult:
            return self.engine.clean(report, ctx, selected, backups, self.bridge.wait)

        run_in_background(
            job,
            lambda run: self._cleaned(run, report),
            lambda message: self._clean_failed(message, report),
        )

    def _cleaned(self, run: RunResult, report: ScanReport) -> None:
        worker.end_exclusive()
        self.home.set_busy(False)
        titles = {i.id: i.title for i in report.items}
        run = dataclasses.replace(run, results=merge_results(run.results))
        self.result.show_result(run, titles, report.capacity.average_game_bytes)
        self.window.navigate("result", tr(strings.RESULT_TITLE, self.lang))

    def _clean_failed(self, message: str, report: ScanReport) -> None:
        worker.end_exclusive()
        self.home.set_busy(False)
        self.show_error(message)
        self.checklist.load(report)

    def back_home(self) -> None:
        self.window.home()
        self.rescan()

    def _show_info(self, message: str) -> None:
        QMessageBox.information(self.window, "CryoSpace", message)

    def _show_error(self, message: str) -> None:
        QMessageBox.warning(self.window, "CryoSpace", tr(strings.FAILED, self.lang) + message)


def build(lang: str, onboard: bool = True) -> MainWindow:
    shell = Shell(lang)
    shell.setParent(shell.window)  # the controller lives as long as the window
    if onboard:
        shell.maybe_onboard()
    # spec 6B: the 1 GB emergency space is always on (created only when there is room).
    from cryospace.guard import emergency

    emergency.ensure_emergency_file(free=shell.engine.system_free())
    shell.start()
    return shell.window
