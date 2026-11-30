from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import MakeCtx
from test_actions import item, make_env
from test_compress_targets import _program
from test_scanner import GB, _item

from cryospace import cli, wof
from cryospace.clean import actions
from cryospace.clean.actions import Outcome, action_for
from cryospace.compress import software
from cryospace.compress.state import Entry, State
from cryospace.model import Category
from cryospace.scanner import DriveSummary, estimate_capacity
from cryospace.settings import Settings
from cryospace.wof import Algo

NOW = datetime(2026, 11, 30, tzinfo=UTC)


def test_compress_software_is_an_admin_action() -> None:
    action = action_for("compress-software")
    assert action is not None and action.needs_admin


def test_compress_software_action_uses_its_own_folder_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profile = tmp_path / "Users" / "me"
    good = _program(tmp_path / "Programs" / "Tool")
    planted = _program(tmp_path / "Elsewhere" / "Victim")  # a tampered plan path
    monkeypatch.setattr(actions, "software_folders", lambda env: [good])
    env = make_env(profile=profile, is_elevated=True)
    result = action_for("compress-software").run(  # type: ignore[union-attr]
        item("compress-software", (str(planted),)), env
    )
    assert result.outcome is Outcome.DONE
    assert result.freed_bytes and result.freed_bytes > 0
    assert wof.file_algo(good / "core.dll") is Algo.XPRESS16K
    assert wof.file_algo(planted / "core.dll") is None
    state = State.load(profile / "AppData" / "Local" / "CryoSpace" / "compressed.json")
    assert software.soft_key(good) in state.entries


def test_compress_software_action_respects_never_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profile = tmp_path / "Users" / "me"
    good = _program(tmp_path / "Programs" / "Tool")
    s = Settings(path=profile / "AppData" / "Local" / "CryoSpace" / "settings.json")
    s.overrides[software.soft_key(good)] = "never"
    s.save()
    monkeypatch.setattr(actions, "software_folders", lambda env: [good])
    result = action_for("compress-software").run(  # type: ignore[union-attr]
        item("compress-software"), make_env(profile=profile, is_elevated=True)
    )
    assert wof.file_algo(good / "core.dll") is None
    assert result.outcome is Outcome.SKIPPED


def test_capacity_reserves_rebound_margin(make_ctx: MakeCtx) -> None:
    drive = DriveSummary("C", 238 * GB, 70 * GB, 0, 0)
    items = [_item("a", Category.SAFE_DELETE, 0, True)]
    free_only = estimate_capacity(drive, items)
    reserved = estimate_capacity(drive, items, reserved_bytes=15 * GB)
    assert reserved.reserved_bytes == 15 * GB
    # 70 G free, 60 G per game: room for 1; minus 15 G reserve: 0 more games
    assert free_only.more_games_default == 0 and reserved.more_games_default == 0
    big = estimate_capacity(
        drive, [_item("b", Category.SAFE_DELETE, 50 * GB, True)], reserved_bytes=15 * GB
    )
    assert big.more_games_default == 1  # (55+50)//60 - 55//60


def test_margin_for_drive(tmp_path: Path) -> None:
    state = State(tmp_path / "c.json")
    state.record(Entry("soft:C:\\A", "C:\\A", "XPRESS16K", 10 * GB, 4 * GB, NOW))
    state.record(Entry("game:7", "E:\\Steam\\G", "LZX", 30 * GB, 20 * GB, NOW))
    assert cli.margin_for_drive(state, Settings(path=tmp_path / "s.json"), "C") == 6 * GB
    off = Settings(path=tmp_path / "s.json", rebound_margin=False)
    assert cli.margin_for_drive(state, off, "C") == 0


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    local = tmp_path / "Local"
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    return local


def test_settings_command(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert (
        cli.main(
            [
                "settings",
                "--mode",
                "smaller",
                "--override",
                "game:70=never",
                "--rebound-margin",
                "off",
                "--lang",
                "zh",
            ]
        )
        == 0
    )
    s = Settings.load()
    assert (s.mode, s.overrides, s.rebound_margin) == ("smaller", {"game:70": "never"}, False)
    assert cli.main(["settings", "--override", "game:70=sometimes"]) == 1


def test_status_and_decompress_all(
    home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = _program(tmp_path / "Programs" / "Tool")
    state = State.load()
    software.compress_program(folder, "faster", state, set(), now=NOW)
    assert cli.main(["status", "--lang", "zh"]) == 0
    out = capsys.readouterr().out
    assert "Tool" in out and "反弹余量" in out
    assert cli.main(["decompress", "--all", "--lang", "zh"]) == 0
    assert wof.file_algo(folder / "core.dll") is None
    assert State.load().entries == {}


def test_compress_game_command_uses_compress_game(
    home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from cryospace import steam
    from cryospace.compress import games
    from cryospace.compress.software import TargetResult

    g = steam.SteamGame(70, "G", tmp_path / "G", tmp_path, 1, None)
    monkeypatch.setattr(steam, "find_steam_root", lambda: tmp_path)
    monkeypatch.setattr(steam, "load_games", lambda r: [g])
    calls: list[int] = []

    def fake(game: steam.SteamGame, mode: str, *a: object, **k: object) -> TargetResult:
        calls.append(game.app_id)
        return TargetResult(game.install_path, "compressed", Algo.LZX, 10 * GB, 6 * GB)

    monkeypatch.setattr(games, "compress_game", fake)
    assert cli.main(["compress", "--game", "70", "--lang", "zh"]) == 0
    assert calls == [70]
    assert "4.0 G" in capsys.readouterr().out
    assert cli.main(["compress", "--game", "71", "--lang", "zh"]) == 1


def test_compress_software_dry_run_lists_folders(
    home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    folder = _program(tmp_path / "Programs" / "Tool")
    monkeypatch.setattr(cli, "software_folders_here", lambda: [folder])
    assert cli.main(["compress", "--software", "--dry-run", "--lang", "zh"]) == 0
    assert str(folder) in capsys.readouterr().out
    assert wof.file_algo(folder / "core.dll") is None


@pytest.mark.parametrize(
    "name",
    [
        "Windows Mail",
        "Windows NT",
        "Windows Media Player",
        "Windows Photo Viewer",
        "Windows Sidebar",
        "WindowsPowerShell",
        "Internet Explorer",
        "ModifiableWindowsApps",
        "Uninstall Information",
        "Microsoft.NET",
        "Reference Assemblies",
    ],
)
def test_windows_components_in_program_files_are_never_compressed(name: str) -> None:
    from cryospace.sources.software import SoftwareCompressionEstimateSource

    assert SoftwareCompressionEstimateSource.load_default().is_excluded(name)


def test_status_explains_missing_emergency_space(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from cryospace.guard import task

    monkeypatch.setattr(
        task, "installed", lambda runner=None: {task.DAILY: False, task.HOURLY: False}
    )
    assert cli.main(["status", "--lang", "zh"]) == 0
    out = capsys.readouterr().out
    assert "protect on" in out.split("救急空间")[1]
