"""Builds the main window with all pages (filled in page by page)."""

from __future__ import annotations

from cryospace.gui.main_window import MainWindow


def build(lang: str) -> MainWindow:
    return MainWindow(lang=lang)
