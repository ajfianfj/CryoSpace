from pathlib import Path

from conftest import write_file
from test_actions import item, make_env

from cryospace.clean.actions import Outcome, action_for
from cryospace.clean.uninstall import UninstallAction, backup_saves


def _steam(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / "Steam"
    manifest = root / "steamapps" / "appmanifest_70.acf"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(
        '"AppState" { "appid" "70" "name" "G" "installdir" "G" "SizeOnDisk" "5000" }',
        encoding="utf-8",
    )
    (root / "steamapps" / "common" / "G").mkdir(parents=True)
    return root, manifest


def test_uninstall_maps_to_action() -> None:
    assert isinstance(action_for("uninstall-70"), UninstallAction)
    action = action_for("uninstall-70")
    assert action is not None and not action.needs_admin


def test_uninstalled_in_steam_is_done_with_size(tmp_path: Path) -> None:
    root, manifest = _steam(tmp_path)
    opened: list[str] = []

    def wait(prompt: object) -> None:
        manifest.unlink()  # the user confirmed in Steam's dialog

    env = make_env(steam_root=root, is_elevated=False, open_url=opened.append, wait_user=wait)
    result = action_for("uninstall-70").run(item("uninstall-70"), env)  # type: ignore[union-attr]
    assert opened == ["steam://uninstall/70"]
    assert result.outcome is Outcome.DONE
    assert result.freed_bytes == 5000


def test_user_cancelled_in_steam(tmp_path: Path) -> None:
    root, manifest = _steam(tmp_path)
    env = make_env(
        steam_root=root, is_elevated=False, open_url=lambda u: None, wait_user=lambda p: None
    )
    result = action_for("uninstall-70").run(item("uninstall-70"), env)  # type: ignore[union-attr]
    assert result.outcome is Outcome.SKIPPED
    assert result.freed_bytes is None
    assert manifest.exists()
    assert (root / "steamapps" / "common" / "G").exists()  # we never touch game files


def test_missing_manifest_or_no_steam(tmp_path: Path) -> None:
    opened: list[str] = []
    for root in (None, tmp_path / "nothing"):
        env = make_env(
            steam_root=root, is_elevated=False, open_url=opened.append, wait_user=lambda p: None
        )
        result = action_for("uninstall-70").run(item("uninstall-70"), env)  # type: ignore[union-attr]
        assert result.outcome is Outcome.FAILED
        assert result.message is not None
    assert opened == []


def test_backup_copies_saves_and_keeps_originals(tmp_path: Path) -> None:
    root = tmp_path / "Steam"
    save = write_file(root / "userdata" / "1" / "70" / "remote" / "slot1.sav", 100)
    dest = backup_saves(root, 70, "Game: The Name?", tmp_path / "backup")
    assert dest is not None
    copied = list(dest.rglob("slot1.sav"))
    assert len(copied) == 1
    assert copied[0].read_bytes() == save.read_bytes()
    assert save.exists()
    assert ":" not in dest.name and "?" not in dest.name


def test_backup_without_saves_returns_none(tmp_path: Path) -> None:
    assert backup_saves(tmp_path / "Steam", 70, "G", tmp_path / "backup") is None
