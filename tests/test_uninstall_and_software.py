from datetime import timedelta
from pathlib import Path

import pytest
from conftest import NOW, MakeCtx, write_file

from cryospace import steam
from cryospace.model import Category, Status
from cryospace.sizer import measure
from cryospace.sources.software import SOFTWARE_RATIO, SoftwareCompressionEstimateSource
from cryospace.sources.uninstall import MIN_IDLE_DAYS, UninstallCandidateSource


def _game(app_id: int, size: int, days_ago: int | None, drive: str = "E") -> steam.SteamGame:
    return steam.SteamGame(
        app_id=app_id,
        name=f"Game {app_id}",
        install_path=Path(f"{drive}:\\Steam\\steamapps\\common\\G{app_id}"),
        library=Path(f"{drive}:\\Steam"),
        size_on_disk=size,
        last_played=None if days_ago is None else NOW - timedelta(days=days_ago),
    )


@pytest.fixture
def games(monkeypatch: pytest.MonkeyPatch) -> list[steam.SteamGame]:
    result = [
        _game(1, 10_000_000_000, 40),
        _game(2, 80_000_000_000, 100),
        _game(3, 50_000_000_000, MIN_IDLE_DAYS - 1),
        _game(4, 20_000_000_000, None),
        _game(5, 90_000_000_000, 365, drive="D"),
    ]
    monkeypatch.setattr(steam, "load_games", lambda root: result)
    return result


def test_lists_idle_games_on_selected_drive_largest_first(
    make_ctx: MakeCtx, games: list[steam.SteamGame]
) -> None:
    items = list(UninstallCandidateSource().scan(make_ctx(drive="E", steam_root=Path("x"))))
    assert [i.id for i in items] == ["uninstall-2", "uninstall-4", "uninstall-1"]
    for i in items:
        assert i.category is Category.UNINSTALL
        assert i.permanent and not i.default_checked
        assert i.status is Status.MEASURED
        assert i.frees_drive == "E"


def test_recently_played_game_is_not_listed(
    make_ctx: MakeCtx, games: list[steam.SteamGame]
) -> None:
    ids = {i.id for i in UninstallCandidateSource().scan(make_ctx(drive="E", steam_root=Path("x")))}
    assert "uninstall-3" not in ids


def test_never_played_text_and_days_text(make_ctx: MakeCtx, games: list[steam.SteamGame]) -> None:
    items = {
        i.id: i for i in UninstallCandidateSource().scan(make_ctx(drive="E", steam_root=Path("x")))
    }
    assert "从未玩过" in items["uninstall-4"].explanation.zh
    assert "never" in items["uninstall-4"].explanation.en.lower()
    assert "100" in items["uninstall-2"].explanation.zh


def test_game_on_other_drive_is_not_listed(make_ctx: MakeCtx, games: list[steam.SteamGame]) -> None:
    ids = {i.id for i in UninstallCandidateSource().scan(make_ctx(drive="E", steam_root=Path("x")))}
    assert "uninstall-5" not in ids


def test_no_steam_no_items(make_ctx: MakeCtx) -> None:
    assert list(UninstallCandidateSource().scan(make_ctx(steam_root=None))) == []


# --- software compression estimate -------------------------------------------------


def test_excludes_listed_folders_and_applies_ratio(
    make_ctx: MakeCtx, fake_env: dict[str, str]
) -> None:
    pf, pf86 = Path(fake_env["PROGRAMFILES"]), Path(fake_env["PROGRAMFILES(X86)"])
    write_file(pf / "SomeApp" / "app.exe", 1_000_000)
    write_file(pf / "Microsoft Office" / "word.exe", 1_000_000)  # first level, counted
    write_file(pf / "Microsoft" / "Edge" / "msedge.exe", 1_000_000)  # excluded
    write_file(pf / "Microsoft" / "Teams" / "teams.exe", 1_000_000)  # counted
    write_file(pf86 / "Steam" / "steamapps" / "common" / "G" / "g.pak", 5_000_000)  # excluded
    write_file(pf86 / "EasyAntiCheat_EOS" / "eac.sys", 1_000_000)  # excluded
    write_file(Path(fake_env["LOCALAPPDATA"]) / "Programs" / "VSCode" / "code.exe", 1_000_000)
    counted = sum(
        measure(p).bytes
        for p in (
            pf / "SomeApp",
            pf / "Microsoft Office",
            pf / "Microsoft" / "Teams",
            Path(fake_env["LOCALAPPDATA"]) / "Programs" / "VSCode",
        )
    )
    [item] = SoftwareCompressionEstimateSource.load_default().scan(make_ctx())
    assert item.id == "compress-software"
    assert item.bytes == int(counted * SOFTWARE_RATIO)
    assert item.category is Category.COMPRESSION
    assert item.status is Status.ESTIMATED
    assert item.default_checked and not item.permanent


def test_ratio_is_spike_median() -> None:
    assert SOFTWARE_RATIO == 0.45


def test_no_program_folders_no_item(make_ctx: MakeCtx) -> None:
    assert list(SoftwareCompressionEstimateSource.load_default().scan(make_ctx())) == []
