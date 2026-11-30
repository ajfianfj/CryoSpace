import subprocess
from pathlib import Path

from cryospace.clean.guard import check_root


def test_normal_cache_dir_is_safe(tmp_path: Path) -> None:
    d = tmp_path / "Local" / "pip" / "cache"
    d.mkdir(parents=True)
    assert check_root(d, [], None) is None


def test_missing(tmp_path: Path) -> None:
    assert check_root(tmp_path / "nope", [], None) == "missing"


def test_not_a_directory(tmp_path: Path) -> None:
    f = tmp_path / "f.txt"
    f.write_text("x")
    assert check_root(f, [], None) == "not a directory"


def test_reparse_point(tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.mkdir()
    link = tmp_path / "link"
    subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True
    )
    assert check_root(link, [], None) == "reparse point"


def test_drive_root(tmp_path: Path) -> None:
    assert check_root(Path(tmp_path.anchor), [], None) == "drive root"


def test_too_shallow(tmp_path: Path) -> None:
    # C:\Users has two components: anchor + "Users".
    assert check_root(Path(tmp_path.anchor) / "Users", [], None) == "too shallow"


def test_inside_game_folder(tmp_path: Path) -> None:
    lib = tmp_path / "Steam"
    game = lib / "steamapps" / "common" / "Game" / "cache"
    game.mkdir(parents=True)
    assert check_root(game, [lib], None) == "inside game folder"
    assert check_root(lib / "steamapps" / "common", [lib], None) == "inside game folder"


def test_profile_folder(tmp_path: Path) -> None:
    profile = tmp_path / "Users" / "me"
    profile.mkdir(parents=True)
    assert check_root(profile, [], profile) == "profile folder"
