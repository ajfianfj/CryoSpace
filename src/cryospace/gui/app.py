"""Desktop app entry point.

The windowed exe also receives the hidden commands used by the scheduled task and the
elevated copy (``_guard``, ``_execute-plan``, ``_run-undo``); those never open a window.
"""

from __future__ import annotations

import sys
from collections.abc import Sequence

HIDDEN_COMMANDS = ("_guard", "_execute-plan", "_run-undo")


def icon_path() -> str:
    """The ice-crystal icon (drawn by scripts/make_icon.py)."""
    from importlib import resources

    return str(resources.files("cryospace").joinpath("gui/icons/cryospace.ico"))


def build_window(lang: str, onboard: bool = True):  # type: ignore[no-untyped-def]
    from cryospace.gui.shell import build

    return build(lang, onboard)


def run(argv: Sequence[str]) -> int:
    args = list(argv)
    if args and args[0] in HIDDEN_COMMANDS:
        return _run_hidden(args)

    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QFont, QIcon
    from PySide6.QtWidgets import QApplication

    from cryospace.gui import theme

    existing = QApplication.instance()
    app = existing if isinstance(existing, QApplication) else QApplication([sys.argv[0], *args])
    font = QFont()
    font.setFamilies(theme.FONT_FAMILIES)
    font.setPointSizeF(theme.BODY_PT)
    app.setFont(font)
    app.setStyleSheet(theme.stylesheet(theme.is_dark()))
    app.setWindowIcon(QIcon(icon_path()))
    smoke = "--smoke-test" in args
    window = build_window(_language(), not smoke)
    window.show()
    if smoke:
        # Leave without the "a task is running, close anyway?" question: nobody is there
        # to answer it, and the start-up scan may still be running.
        QTimer.singleShot(200, window.hide)
        QTimer.singleShot(250, lambda: app.exit(0))
    return int(app.exec())


def _run_hidden(args: list[str]) -> int:
    """The windowed exe has no console: an uncaught exception would pop up PyInstaller's
    error box in front of the user (or behind a scheduled task). Write it to a log instead."""
    from cryospace import cli

    try:
        return cli.main(args)
    except Exception:
        import os
        import traceback
        from datetime import datetime
        from pathlib import Path

        log = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "CryoSpace" / "crash.log"
        try:
            log.parent.mkdir(parents=True, exist_ok=True)
            with log.open("a", encoding="utf-8") as f:
                f.write(f"--- {datetime.now().isoformat(timespec='seconds')} {args[0]}\n")
                f.write(traceback.format_exc())
        except OSError:
            pass
        return 1


def _language() -> str:
    from cryospace.gui.engine import app_language

    return app_language()


def main() -> None:
    sys.exit(run(sys.argv[1:]))
