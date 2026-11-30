"""Regression tests for the phase-3 final review."""

from __future__ import annotations

import http.client
from collections.abc import Iterator
from pathlib import Path

import pytest
from conftest import MakeCtx, write_file
from test_cli_clean import CleanWorld, world  # noqa: F401  (fixture)
from test_make_room import ITEMS, _report
from test_scanner import GB

from cryospace import cli, steam, store
from cryospace.clean import uninstall
from cryospace.make_room import choose_drive, plan_room
from cryospace.steam_cloud import CloudStatus, cloud_status


def _answers(monkeypatch: pytest.MonkeyPatch, *answers: str) -> list[str]:
    prompts: list[str] = []
    it: Iterator[str] = iter(answers)

    def fake_input(prompt: str = "") -> str:
        prompts.append(prompt)
        return next(it)

    monkeypatch.setattr("builtins.input", fake_input)
    return prompts


# I1 — make-room never pre-ticks permanent items or uninstalls ------------------------


def test_make_room_pretick_only_safe_and_reversible(make_ctx: MakeCtx) -> None:
    plan = plan_room(_report(make_ctx, 50 * GB), 143 * GB)  # gap 93 G
    assert plan.suggested == ["user-temp", "pip-cache", "crash-dumps", "hiberfil-reduced"]
    assert "restore-points" in plan.recommended
    assert "uninstall-2" in plan.recommended
    assert not set(plan.suggested) & set(plan.recommended)
    assert plan.enough  # counted together


# I2/I3 — backups: failure drops the game; names never collide ------------------------


def test_backup_names_include_app_id_and_never_collide(tmp_path: Path) -> None:
    root = tmp_path / "Steam"
    write_file(root / "userdata" / "1" / "70" / "remote" / "a.sav", 10)
    write_file(root / "userdata" / "1" / "71" / "remote" / "a.sav", 10)
    a = uninstall.backup_saves(root, 70, "A:B", tmp_path / "bk")
    b = uninstall.backup_saves(root, 71, "A?B", tmp_path / "bk")
    c = uninstall.backup_saves(root, 70, "A:B", tmp_path / "bk")  # same second, same game
    assert a and b and c and len({a, b, c}) == 3
    assert "70" in a.name and "71" in b.name


def test_failed_backup_drops_that_game(
    world: CleanWorld,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from cryospace.model import Category, ScanItem, Status, Text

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
    monkeypatch.setattr(cli, "_cloud_statuses", lambda r, root: {"uninstall-70": CloudStatus.NONE})

    def boom(*a: object) -> Path:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(cli, "backup_saves", boom)
    from test_scanner import FixedSource

    from cryospace.model import ScanContext
    from cryospace.scanner import DriveSummary, Scanner

    report = Scanner([FixedSource(game)]).run_with_drive(
        ScanContext.for_current_machine("C"), DriveSummary("C", 238 * GB, 27 * GB, 0, 0)
    )
    ctx = ScanContext.for_current_machine("C")
    ctx = type(ctx)(**{**ctx.__dict__, "steam_root": Path("x")})
    _answers(monkeypatch, "我了解存档可能丢失", "y", "yes")
    ran: list[list[str]] = []
    monkeypatch.setattr(
        cli, "_run_clean", lambda plan, r, c, lang: ran.append([i.id for i in plan.items])
    )
    cli.clean_selected(report, ctx, ["uninstall-70"], "zh", require_y=True)
    assert ran == [] or ran == [[]]


# I4 — unplugged library drives are skipped; several drives -> ask --------------------


def test_choose_drive_skips_missing_drives() -> None:
    def free(d: str) -> int:
        if d == "Q":
            raise FileNotFoundError("Q:\\")
        return {"C": 10, "E": 20}[d]

    libs = [Path("Q:\\Steam"), Path("C:\\Steam"), Path("E:\\Steam")]
    assert choose_drive(libs, free) == "E"
    assert choose_drive([Path("Q:\\Steam")], free, system_drive="C") == "C"


def test_make_room_asks_drive_when_several_libraries(
    world: CleanWorld,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(steam, "find_steam_root", lambda: Path("C:\\Steam"))
    monkeypatch.setattr(
        steam, "load_library_paths", lambda r: [Path("C:\\Steam"), Path("E:\\Steam")]
    )
    monkeypatch.setattr(
        "shutil.disk_usage", lambda p: type("U", (), {"free": 10 if p.startswith("C") else 20})()
    )
    prompts = _answers(monkeypatch, "C", "q")
    cli.main(["make-room", "25G", "--lang", "zh"])
    assert any("哪个盘" in p and "E" in p for p in prompts)


# I5 — malformed HTTP responses ------------------------------------------------------


def test_http_exceptions_are_failures() -> None:
    def opener(url: str, timeout: float) -> object:
        raise http.client.IncompleteRead(b"partial")

    assert store.fetch_requirement(1, opener) is None


# I6 — after the store fails, a bare number is a size in GB -----------------------------


def test_bare_number_after_fallback_is_gigabytes(
    world: CleanWorld,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    asked: list[int] = []
    monkeypatch.setattr(cli, "fetch_requirement", lambda a: asked.append(a))
    _answers(monkeypatch, "10")
    cli.main(["make-room", "999", "--drive", "C", "--lang", "zh"])
    assert asked == [999]  # only the first lookup
    assert "需要 10.0 G" in capsys.readouterr().out


# Upgraded minors --------------------------------------------------------------------


def test_thousands_separator_and_zero_size() -> None:
    assert store.parse_storage("<li>Storage: 1,500 MB available space</li>") == 1_500_000_000
    assert store.parse_storage("<li>Storage: 1,5 GB</li>") == 1_500_000_000
    assert store.parse_storage("<li>Storage: 0 GB available space</li>") is None


def test_user_folder_without_remotecache_makes_status_unknown(tmp_path: Path) -> None:
    folder = tmp_path / "userdata" / "1" / "70"
    folder.mkdir(parents=True)
    (folder / "remotecache.vdf").write_text(
        '"70" { "a.sav" { "syncstate" "1" } }', encoding="utf-8"
    )
    (tmp_path / "userdata" / "2" / "70" / "remote").mkdir(parents=True)  # no remotecache
    assert cloud_status(tmp_path, 70)[0] is CloudStatus.UNKNOWN


def test_items_fixture_still_importable() -> None:
    assert ITEMS
