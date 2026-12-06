from __future__ import annotations

from typing import Any

import pytest
from pytestqt.qtbot import QtBot

from cryospace.gui import app, theme
from cryospace.gui.main_window import MainWindow
from cryospace.gui.worker import Worker, run_in_background


def test_stylesheets_use_the_design_tokens() -> None:
    light, dark = theme.stylesheet(dark=False), theme.stylesheet(dark=True)
    assert theme.LIGHT["primary"] in light
    assert f"background: {theme.LIGHT['background']}" in light
    assert f"background: {theme.DARK['background']}" in dark
    assert f"background: {theme.DARK['background']}" not in light
    assert "Microsoft YaHei UI" in light


def test_main_window_navigates_and_goes_back(qtbot: QtBot) -> None:
    window = MainWindow(lang="zh")
    qtbot.addWidget(window)
    first, second = window.add_page("a", theme_label("A")), window.add_page("b", theme_label("B"))
    window.navigate("a")
    window.navigate("b")
    assert window.current_name() == "b"
    window.back()
    assert window.current_name() == "a"
    assert first is not second


def theme_label(text: str) -> Any:
    from PySide6.QtWidgets import QLabel

    return QLabel(text)


def test_worker_reports_done_and_failed(qtbot: QtBot) -> None:
    results: list[Any] = []
    errors: list[str] = []
    progress: list[str] = []

    def job(report: Any) -> int:
        report("half")
        return 42

    run_in_background(job, results.append, errors.append, progress.append)
    qtbot.waitUntil(lambda: bool(results), timeout=5000)
    assert results == [42] and progress == ["half"]

    def boom(report: Any) -> int:
        raise RuntimeError("bad")

    w = Worker(boom)
    w.signals.failed.connect(errors.append)
    with qtbot.waitSignal(w.signals.failed, timeout=5000):
        w.start()
    assert "bad" in errors[-1]


def test_smoke_test_flag_starts_and_quits(qtbot: QtBot, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(app, "build_window", lambda lang, onboard=True: MainWindow(lang=lang))
    assert app.run(["--smoke-test"]) == 0


def test_hidden_commands_never_build_a_window(monkeypatch: pytest.MonkeyPatch) -> None:
    from cryospace import cli

    calls: list[list[str]] = []

    def fake_main(argv: Any) -> int:
        calls.append(list(argv))
        return 7

    monkeypatch.setattr(cli, "main", fake_main)
    monkeypatch.setattr(app, "build_window", lambda lang, onboard=True: pytest.fail("window built"))
    assert app.run(["_guard"]) == 7
    assert app.run(["_execute-plan", "a", "b", "c"]) == 7
    assert calls == [["_guard"], ["_execute-plan", "a", "b", "c"]]


def test_worker_survives_window_closing_first() -> None:
    import shiboken6

    w = Worker(lambda report: 1)
    shiboken6.delete(w.signals)  # the window (and its signal receivers) went away
    w.run()  # must not raise
    w2 = Worker(lambda report: (_ for _ in ()).throw(RuntimeError("x")))
    shiboken6.delete(w2.signals)
    w2.run()


def test_icon_file_ships_with_the_app(qtbot: QtBot) -> None:
    from pathlib import Path

    from PySide6.QtGui import QIcon

    path = Path(app.icon_path())
    assert path.is_file() and path.name == "cryospace.ico"
    icon = QIcon(str(path))
    assert not icon.isNull()
    assert len(icon.availableSizes()) >= 6  # small sizes are drawn separately, not scaled


def test_window_gets_the_icon(qtbot: QtBot, monkeypatch: pytest.MonkeyPatch) -> None:
    from PySide6.QtWidgets import QApplication

    monkeypatch.setattr(app, "build_window", lambda lang, onboard=True: MainWindow(lang=lang))
    assert app.run(["--smoke-test"]) == 0
    running = QApplication.instance()
    assert isinstance(running, QApplication) and not running.windowIcon().isNull()
