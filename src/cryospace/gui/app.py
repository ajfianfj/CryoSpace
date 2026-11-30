"""Desktop app entry point.

The windowed exe also receives the hidden commands used by the scheduled task and the
elevated copy (``_guard``, ``_execute-plan``, ``_run-undo``); those never open a window.
"""

from __future__ import annotations

import sys
from collections.abc import Sequence

HIDDEN_COMMANDS = ("_guard", "_execute-plan", "_run-undo")


def build_window(lang: str, onboard: bool = True):  # type: ignore[no-untyped-def]
    from cryospace.gui.shell import build

    return build(lang, onboard)


def run(argv: Sequence[str]) -> int:
    args = list(argv)
    if args and args[0] in HIDDEN_COMMANDS:
        from cryospace import cli

        return cli.main(args)

    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QFont
    from PySide6.QtWidgets import QApplication

    from cryospace.gui import theme

    existing = QApplication.instance()
    app = existing if isinstance(existing, QApplication) else QApplication([sys.argv[0], *args])
    font = QFont()
    font.setFamilies(theme.FONT_FAMILIES)
    font.setPointSizeF(theme.BODY_PT)
    app.setFont(font)
    app.setStyleSheet(theme.stylesheet(theme.is_dark()))
    smoke = "--smoke-test" in args
    window = build_window(_language(), not smoke)
    window.show()
    if smoke:
        QTimer.singleShot(200, window.close)
        QTimer.singleShot(250, app.quit)
    return int(app.exec())


def _language() -> str:
    from cryospace.cli import default_lang
    from cryospace.settings import Settings

    chosen = getattr(Settings.load(), "language", "auto")
    return chosen if chosen in ("zh", "en") else default_lang()


def main() -> None:
    sys.exit(run(sys.argv[1:]))
