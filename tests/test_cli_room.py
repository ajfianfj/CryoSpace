"""CLI: make-room, the double-click menu, and the uninstall safety prompt."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from test_cli_clean import CleanWorld, world  # noqa: F401  (fixture)
from test_scanner import GB

from cryospace import cli, steam, store
from cryospace.model import Category, ScanItem, Status, Text
from cryospace.steam_cloud import CloudStatus


def _answers(monkeypatch: pytest.MonkeyPatch, *answers: str) -> list[str]:
    prompts: list[str] = []
    it: Iterator[str] = iter(answers)

    def fake_input(prompt: str = "") -> str:
        prompts.append(prompt)
        return next(it)

    monkeypatch.setattr("builtins.input", fake_input)
    return prompts


@pytest.fixture
def no_network(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    asked: list[int] = []

    def fetch(app_id: int) -> store.StoreInfo | None:
        asked.append(app_id)
        if app_id == 2358720:
            return store.StoreInfo("黑神话：悟空", "Black Myth: Wukong", 130 * GB)
        return None

    monkeypatch.setattr(cli, "fetch_requirement", fetch)
    monkeypatch.setattr(steam, "find_steam_root", lambda: None)
    return asked


def test_make_room_with_size_shows_gap_and_cleans(
    world: CleanWorld,  # noqa: F811
    no_network: list[int],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # free 27 G, need 25 G -> target 27.5 G, gap 0.5 G; the default (pip 1 G) covers it
    _answers(monkeypatch, "", "y")
    assert cli.main(["make-room", "25G", "--drive", "C", "--lang", "zh"]) == 0
    out = capsys.readouterr().out
    assert "还差 0.5 G" in out
    assert "清理结果" in out
    assert no_network == []


def test_make_room_with_app_id_uses_store(
    world: CleanWorld,  # noqa: F811
    no_network: list[int],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _answers(monkeypatch, "q")
    cli.main(
        ["make-room", "https://store.steampowered.com/app/2358720/", "--drive", "C", "--lang", "zh"]
    )
    out = capsys.readouterr().out
    assert no_network == [2358720]
    assert "《黑神话：悟空》需要 130.0 G" in out and "143.0 G" in out


def test_make_room_store_failure_asks_for_size(
    world: CleanWorld,  # noqa: F811
    no_network: list[int],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _answers(monkeypatch, "10G")
    cli.main(["make-room", "999", "--drive", "C", "--lang", "zh"])
    out = capsys.readouterr().out
    assert "查不到" in out
    assert "现在就装得下" in out  # 10 G * 1.1 = 11 G < 27 G free


def test_double_click_menu_routes_to_make_room(
    world: CleanWorld,  # noqa: F811
    no_network: list[int],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(cli, "default_lang", lambda: "zh")
    monkeypatch.setattr(cli, "make_room_flow", lambda game, drive, lang: print("ROOM", game))
    _answers(monkeypatch, "2", "")
    assert cli.main([]) == 0
    assert "ROOM None" in capsys.readouterr().out


def test_double_click_menu_enter_means_free_up(
    world: CleanWorld,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _answers(monkeypatch, "", "", "y", "")
    assert cli.main([]) == 0
    assert not (world.cache / "a.whl").exists()


def test_uninstall_warning_phrase_required(
    world: CleanWorld,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from test_scanner import FixedSource

    from cryospace.model import ScanContext
    from cryospace.scanner import DriveSummary, Scanner, ScanReport

    game = ScanItem(
        "uninstall-70",
        Category.UNINSTALL,
        Text("大游戏", "Big game"),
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
    monkeypatch.setattr(cli, "_cloud_statuses", lambda r, root: {"uninstall-70": CloudStatus.NONE})
    monkeypatch.setattr(cli, "interactive", lambda: True)
    opened: list[str] = []
    prompts = _answers(monkeypatch, "不了解")
    assert cli.main(["clean", "--items", "uninstall-70", "--yes", "--lang", "zh"]) == 1
    assert any("我了解存档可能丢失" in p for p in prompts)
    assert opened == []
