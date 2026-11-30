"""Regression tests for the phase-3 deferred minor findings."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from test_actions import item, make_env
from test_cli_clean import CleanWorld, world  # noqa: F401  (fixture)
from test_store import FakeResponse

from cryospace import cli, store
from cryospace.clean.actions import Outcome, action_for


def _answers(monkeypatch: pytest.MonkeyPatch, *answers: str) -> list[str]:
    prompts: list[str] = []
    it: Iterator[str] = iter(answers)

    def fake_input(prompt: str = "") -> str:
        prompts.append(prompt)
        return next(it)

    monkeypatch.setattr("builtins.input", fake_input)
    return prompts


# 1. Control characters in store names are removed before printing -------------------


def test_store_names_have_no_control_characters() -> None:
    body = json.dumps(
        {
            "1": {
                "success": True,
                "data": {
                    "name": "Evil\x1b[2J\x07 Game\x9b",
                    "pc_requirements": {"minimum": "<li>Storage: 10 GB</li>"},
                },
            }
        }
    ).encode()

    def opener(url: str, timeout: float) -> FakeResponse:
        return FakeResponse(body)

    info = store.fetch_requirement(1, opener)
    assert info is not None
    assert info.name_en == "Evil[2J Game"
    assert info.name_zh == "Evil[2J Game"


# 2. "Not uninstalled" message doesn't claim the user cancelled -----------------------


def test_not_uninstalled_message_is_neutral(tmp_path: Path) -> None:
    root = tmp_path / "Steam"
    manifest = root / "steamapps" / "appmanifest_70.acf"
    manifest.parent.mkdir(parents=True)
    manifest.write_text('"AppState" { "appid" "70" "SizeOnDisk" "5" }', encoding="utf-8")
    env = make_env(
        steam_root=root, is_elevated=False, open_url=lambda u: None, wait_user=lambda p: None
    )
    result = action_for("uninstall-70").run(item("uninstall-70"), env)  # type: ignore[union-attr]
    assert result.outcome is Outcome.SKIPPED
    assert result.message is not None
    assert "取消了" not in result.message.zh
    assert "Steam 还没有卸载" in result.message.zh


# 5. Never open steam:// from an elevated session -------------------------------------


def test_uninstall_refused_when_elevated(tmp_path: Path) -> None:
    root = tmp_path / "Steam"
    manifest = root / "steamapps" / "appmanifest_70.acf"
    manifest.parent.mkdir(parents=True)
    manifest.write_text('"AppState" { "appid" "70" "SizeOnDisk" "5" }', encoding="utf-8")
    opened: list[str] = []
    env = make_env(
        steam_root=root, is_elevated=True, open_url=opened.append, wait_user=lambda p: None
    )
    result = action_for("uninstall-70").run(item("uninstall-70"), env)  # type: ignore[union-attr]
    assert opened == []
    assert result.outcome is Outcome.SKIPPED
    assert result.message is not None and "管理员" in result.message.zh


# 4. Uninstalling needs an interactive console ----------------------------------------


def test_clean_uninstall_without_console_exits_cleanly(
    world: CleanWorld,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from test_scanner import GB, FixedSource

    from cryospace.model import Category, ScanContext, ScanItem, Status, Text
    from cryospace.scanner import DriveSummary, Scanner, ScanReport

    game = ScanItem(
        "uninstall-70",
        Category.UNINSTALL,
        Text("大游戏", "Big"),
        Text("e", "e"),
        50 * GB,
        Status.MEASURED,
        False,
        True,
        "C",
    )
    report = Scanner([FixedSource(game)]).run_with_drive(
        ScanContext.for_current_machine("C"), DriveSummary("C", 238 * GB, 27 * GB, 0, 0)
    )

    class FakeScanner:
        def run(self, ctx: object, progress: object = None) -> ScanReport:
            return report

    monkeypatch.setattr(Scanner, "create_default", staticmethod(lambda deep: FakeScanner()))
    monkeypatch.setattr(cli, "interactive", lambda: False)

    def no_input(prompt: str = "") -> str:
        raise EOFError

    monkeypatch.setattr("builtins.input", no_input)
    assert cli.main(["clean", "--items", "uninstall-70", "--yes", "--lang", "zh"]) == 1
    assert "交互" in capsys.readouterr().err


def test_eof_anywhere_is_a_clean_exit(
    world: CleanWorld,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def no_input(prompt: str = "") -> str:
        raise EOFError

    monkeypatch.setattr("builtins.input", no_input)
    assert cli.main(["undo", "--lang", "zh"]) in (0, 1)  # nothing to undo, or clean exit
    monkeypatch.setattr(cli, "make_room_flow", lambda *a: input())
    assert cli.main(["make-room", "--drive", "C", "--lang", "zh"]) == 1


# 6. Unrecognised menu input asks again ------------------------------------------------


def test_menu_asks_again_on_unknown_input(
    world: CleanWorld,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prompts = _answers(monkeypatch, "3", "x", "q", "")
    assert cli.main([]) == 0
    assert sum("请选择" in p or "Choose" in p for p in prompts) == 3


# 3. Option 2 saves its result with its own report's titles ---------------------------


def test_make_room_result_file_uses_its_own_titles(
    world: CleanWorld,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from test_scanner import GB, FixedSource

    from cryospace.clean.actions import ActionResult
    from cryospace.clean.executor import RunResult
    from cryospace.model import Category, ScanContext, ScanItem, Status, Text
    from cryospace.scanner import DriveSummary, Scanner

    other = ScanItem(
        "uninstall-70",
        Category.UNINSTALL,
        Text("别的盘的游戏", "Game on E"),
        Text("e", "e"),
        GB,
        Status.MEASURED,
        False,
        True,
        "E",
    )
    e_report = Scanner([FixedSource(other)]).run_with_drive(
        ScanContext.for_current_machine("E"), DriveSummary("E", 500 * GB, 9 * GB, 0, 0)
    )
    run = RunResult(
        "E", [ActionResult("uninstall-70", Outcome.DONE, GB)], {"E": 1}, {"E": 2}, False
    )
    monkeypatch.setattr(cli, "make_room_flow", lambda game, drive, lang: (run, e_report))
    monkeypatch.setattr(cli, "default_lang", lambda: "zh")
    _answers(monkeypatch, "2", "")
    assert cli.main([]) == 0
    [result] = tmp_path.glob("CryoSpace-*-结果.txt")
    assert "别的盘的游戏" in result.read_text(encoding="utf-8")
