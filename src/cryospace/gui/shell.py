"""Wires the pages together: scanning, navigation, and the flows started from the home page."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QObject

from cryospace.gui import strings
from cryospace.gui.engine import Engine, real_engine
from cryospace.gui.main_window import MainWindow
from cryospace.gui.pages.home import HomePage
from cryospace.gui.strings import tr
from cryospace.gui.theme import is_dark
from cryospace.gui.worker import run_in_background
from cryospace.model import ScanContext
from cryospace.scanner import ScanReport


class Shell(QObject):
    def __init__(self, lang: str, engine: Engine | None = None) -> None:
        super().__init__()
        self.lang = lang
        self.engine = engine or real_engine()
        self.window = MainWindow(lang)
        self.ctx: ScanContext | None = None
        self.report: ScanReport | None = None
        self.drive: str | None = None
        self.home = HomePage(lang, dark=is_dark())
        self.window.add_page("home", self.home)
        self.window.navigate("home")
        self.home.drive_changed.connect(self.scan)
        self.home.rescan_clicked.connect(self.rescan)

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

        run_in_background(job, self._scanned, self._failed)

    def _scanned(self, value: tuple[ScanContext, ScanReport, list[str], int]) -> None:
        self.ctx, self.report, drives, system_free = value
        self.home.set_busy(False)
        self.home.show_report(self.report, drives, system_free)

    def _failed(self, message: str) -> None:
        self.home.set_busy(False)
        self.home.progress_label.setText(tr(strings.FAILED, self.lang) + message)
        self.home.progress_label.setVisible(True)


def build(lang: str) -> MainWindow:
    shell = Shell(lang)
    shell.setParent(shell.window)  # the controller lives as long as the window
    shell.start()
    return shell.window
