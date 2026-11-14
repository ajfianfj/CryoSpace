from datetime import UTC, datetime
from pathlib import Path

import pytest

from cryospace import steam

CIV = "Sid Meier's Civilization VI"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _vdf_path(p: Path) -> str:
    return str(p).replace("\\", "\\\\")


@pytest.fixture
def fake_steam(tmp_path: Path) -> Path:
    """Steam root with its own library plus a second library on 'another drive'."""
    root = tmp_path / "Steam"
    lib2 = tmp_path / "Library2"
    _write(
        root / "steamapps" / "libraryfolders.vdf",
        f'''"libraryfolders"
{{
    "0" {{ "path" "{_vdf_path(root)}" "apps" {{ "228980" "1" }} }}
    "1" {{ "path" "{_vdf_path(lib2)}" "apps" {{ "289070" "1" "999" "1" }} }}
}}''',
    )
    # Real game on library 2.
    _write(
        lib2 / "steamapps" / "appmanifest_289070.acf",
        f'"AppState" {{ "appid" "289070" "name" "{CIV}" "installdir" "{CIV}" '
        '"SizeOnDisk" "21361915373" }',
    )
    (lib2 / "steamapps" / "common" / CIV).mkdir(parents=True)
    # Manifest whose folder is gone.
    _write(
        lib2 / "steamapps" / "appmanifest_999.acf",
        '"AppState" { "appid" "999" "name" "Ghost" "installdir" "Ghost" "SizeOnDisk" "5" }',
    )
    # Steamworks Shared redistributables: not a game.
    _write(
        root / "steamapps" / "appmanifest_228980.acf",
        '"AppState" { "appid" "228980" "name" "Steamworks Common Redistributables" '
        '"installdir" "Steamworks Shared" "SizeOnDisk" "233591553" }',
    )
    (root / "steamapps" / "common" / "Steamworks Shared").mkdir(parents=True)
    _write(
        root / "userdata" / "123" / "config" / "localconfig.vdf",
        '"UserLocalConfigStore" { "Software" { "Valve" { "Steam" { "apps" { '
        '"289070" { "LastPlayed" "1762000000" } } } } } }',
    )
    return root


def test_load_games_returns_installed_games_with_last_played(fake_steam: Path) -> None:
    games = steam.load_games(fake_steam)
    assert len(games) == 1
    g = games[0]
    assert g.app_id == 289070
    assert g.name == CIV
    assert g.size_on_disk == 21361915373
    assert g.last_played == datetime.fromtimestamp(1762000000, UTC)
    assert g.install_path.parts[-3:] == ("steamapps", "common", CIV)
    assert g.library == fake_steam.parent / "Library2"


def test_no_local_config_last_played_is_none(fake_steam: Path) -> None:
    (fake_steam / "userdata" / "123" / "config" / "localconfig.vdf").unlink()
    assert steam.load_games(fake_steam)[0].last_played is None


def test_last_played_takes_newest_across_users(fake_steam: Path) -> None:
    _write(
        fake_steam / "userdata" / "456" / "config" / "localconfig.vdf",
        '"UserLocalConfigStore" { "Software" { "Valve" { "Steam" { "apps" { '
        '"289070" { "LastPlayed" "1763000000" } } } } } }',
    )
    assert steam.load_games(fake_steam)[0].last_played == datetime.fromtimestamp(1763000000, UTC)


def test_load_library_paths_returns_all_libraries(fake_steam: Path) -> None:
    assert steam.load_library_paths(fake_steam) == [fake_steam, fake_steam.parent / "Library2"]


def test_missing_libraryfolders_falls_back_to_root(tmp_path: Path) -> None:
    (tmp_path / "steamapps").mkdir()
    assert steam.load_library_paths(tmp_path) == [tmp_path]


def test_corrupt_manifest_is_skipped(fake_steam: Path) -> None:
    lib2 = fake_steam.parent / "Library2"
    _write(lib2 / "steamapps" / "appmanifest_5.acf", '"AppState" { "appid" ')
    assert [g.app_id for g in steam.load_games(fake_steam)] == [289070]


def test_absurd_last_played_is_ignored(fake_steam: Path) -> None:
    _write(
        fake_steam / "userdata" / "123" / "config" / "localconfig.vdf",
        '"UserLocalConfigStore" { "Software" { "Valve" { "Steam" { "apps" { '
        '"289070" { "LastPlayed" "99999999999999999" } } } } } }',
    )
    assert steam.load_games(fake_steam)[0].last_played is None
