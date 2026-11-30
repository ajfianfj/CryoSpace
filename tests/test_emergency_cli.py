from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from test_cli_clean import CleanWorld, world  # noqa: F401  (fixture)

from cryospace import cli
from cryospace.guard import check, emergency, task


def _answers(monkeypatch: pytest.MonkeyPatch, *answers: str) -> list[str]:
    prompts: list[str] = []
    it: Iterator[str] = iter(answers)

    def fake_input(prompt: str = "") -> str:
        prompts.append(prompt)
        return next(it)

    monkeypatch.setattr("builtins.input", fake_input)
    return prompts


def _record(log: list[Any], entry: Any, result: Any = None) -> Callable[..., Any]:
    """A fake that appends ``entry`` to ``log`` and returns ``result``."""

    def fake(*args: Any, **kwargs: Any) -> Any:
        log.append(entry(*args, **kwargs) if callable(entry) else entry)
        return result

    return fake


@pytest.fixture
def no_tasks(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    calls: list[Any] = []
    monkeypatch.setattr(
        task, "install_daily", _record(calls, lambda cmd, runner=None: ("daily", cmd), True)
    )
    monkeypatch.setattr(task, "uninstall", _record(calls, ("uninstall", None)))
    monkeypatch.setattr(
        task, "set_hourly", _record(calls, lambda cmd, on, runner=None: ("hourly", on), True)
    )
    monkeypatch.setattr(
        task, "installed", lambda runner=None: {task.DAILY: True, task.HOURLY: False}
    )
    return calls


def test_protect_on_installs_task_and_emergency_file(
    no_tasks: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    made: list[bool] = []
    monkeypatch.setattr(emergency, "ensure_emergency_file", _record(made, True, True))
    assert cli.main(["protect", "on", "--lang", "zh"]) == 0
    assert no_tasks[0][0] == "daily" and "_guard" in str(no_tasks[0][1])
    assert made == [True]


def test_protect_off_keeps_emergency_file(
    no_tasks: list[Any], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    released: list[bool] = []
    monkeypatch.setattr(emergency, "release_emergency_file", _record(released, True, 0))
    assert cli.main(["protect", "off", "--lang", "zh"]) == 0
    assert no_tasks == [("uninstall", None)]
    assert released == []  # the emergency space can't be switched off
    assert "救急空间" in capsys.readouterr().out


def test_status_shows_protection(no_tasks: list[Any], capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["status", "--lang", "zh"]) == 0
    out = capsys.readouterr().out
    assert "每天检查：已开启" in out and "救急空间" in out


def test_hidden_guard_runs_the_check(monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[bool] = []
    monkeypatch.setattr(cli, "real_guard_env", lambda: "ENV")
    monkeypatch.setattr(check, "run_guard", _record(ran, lambda env: env == "ENV"))
    assert cli.main(["_guard"]) == 0
    assert ran == [True]


# --- emergency mode ------------------------------------------------------------------


def test_emergency_order_and_recreates_space(
    world: CleanWorld,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    steps: list[str] = []
    monkeypatch.setattr(emergency, "release_emergency_file", _record(steps, "release", 1 << 30))
    monkeypatch.setattr(emergency, "ensure_emergency_file", _record(steps, "recreate", True))
    monkeypatch.setattr(cli, "real_guard_env", lambda: "ENV")
    monkeypatch.setattr(check, "run_guard", _record(steps, "compress"))
    monkeypatch.setattr(cli, "system_free", lambda: 50 * 10**9)
    _answers(monkeypatch, "y")  # confirm the safe-delete clean
    assert cli.main(["emergency", "--lang", "zh"]) == 0
    assert steps[0] == "release" and steps[-1] == "recreate"
    assert "compress" in steps
    assert not (world.cache / "a.whl").exists()  # the safe-delete item ran


def test_runs_when_nothing_writable(
    world: CleanWorld,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("x")
    monkeypatch.setenv("LOCALAPPDATA", str(blocker))  # nothing under it can be created
    monkeypatch.setattr(cli, "real_guard_env", lambda: "ENV")
    monkeypatch.setattr(check, "run_guard", lambda env: None)
    monkeypatch.setattr(cli, "system_free", lambda: 100)
    from cryospace.clean import history

    def no_write(*a: object, **k: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(history, "record", no_write)
    _answers(monkeypatch, "y", "q")
    assert cli.main(["emergency", "--lang", "zh"]) == 0


def test_double_click_offers_emergency_when_almost_full(
    world: CleanWorld,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    offered: list[bool] = []
    monkeypatch.setattr(cli, "system_free", lambda: 300 * 10**6)
    monkeypatch.setattr(cli, "cmd_emergency", _record(offered, True, 0))
    monkeypatch.setattr(cli, "default_lang", lambda: "zh")
    _answers(monkeypatch, "y", "")
    assert cli.main([]) == 0
    assert offered == [True]


def test_double_click_option_3_compresses_after_y(
    world: CleanWorld,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def fake_compress(args: Any, lang: str) -> int:
        calls.append("software" if args.software else "games")
        return 0

    monkeypatch.setattr(cli, "cmd_compress", fake_compress)
    monkeypatch.setattr(cli, "system_free", lambda: 50 * 10**9)
    _answers(monkeypatch, "3", "y", "")
    assert cli.main([]) == 0
    assert calls == ["software", "games"]


def test_double_click_option_3_needs_y(
    world: CleanWorld,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(cli, "cmd_compress", _record(calls, "x", 0))
    monkeypatch.setattr(cli, "system_free", lambda: 50 * 10**9)
    _answers(monkeypatch, "3", "", "")
    assert cli.main([]) == 0
    assert calls == []
