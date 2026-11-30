from datetime import timedelta
from pathlib import Path

import pytest
from conftest import NOW, MakeCtx

from cryospace import steam
from cryospace.steam_cloud import CloudStatus, cloud_status, save_folders


def _entry(name: str, syncstate: str = "1") -> str:
    return (
        f'"{name}" {{ "root" "0" "size" "10" "localtime" "1" "time" "1" '
        f'"remotetime" "1" "sha" "ab" "syncstate" "{syncstate}" }}'
    )


def _cache(root: Path, user: str, app_id: int, *entries: str) -> Path:
    folder = root / "userdata" / user / str(app_id)
    folder.mkdir(parents=True, exist_ok=True)
    body = " ".join(entries)
    (folder / "remotecache.vdf").write_text(
        f'"{app_id}" {{ "ChangeNumber" "6" "OSType" "0" {body} }}', encoding="utf-8"
    )
    return folder


def test_all_synced(tmp_path: Path) -> None:
    _cache(tmp_path, "1", 70, _entry("a.sav"), _entry("b.sav"))
    assert cloud_status(tmp_path, 70) == (CloudStatus.SYNCED, 2)


def test_one_file_unsynced_is_unknown(tmp_path: Path) -> None:
    _cache(tmp_path, "1", 70, _entry("a.sav"), _entry("b.sav", "2"))
    assert cloud_status(tmp_path, 70) == (CloudStatus.UNKNOWN, 2)


def test_no_files_or_no_cache_is_none(tmp_path: Path) -> None:
    _cache(tmp_path, "1", 70)
    assert cloud_status(tmp_path, 70) == (CloudStatus.NONE, 0)
    assert cloud_status(tmp_path, 999) == (CloudStatus.NONE, 0)


def test_corrupt_is_unknown(tmp_path: Path) -> None:
    folder = tmp_path / "userdata" / "1" / "70"
    folder.mkdir(parents=True)
    (folder / "remotecache.vdf").write_text('"70" { "a.sav" { ', encoding="utf-8")
    assert cloud_status(tmp_path, 70)[0] is CloudStatus.UNKNOWN


def test_multiple_users_any_unknown_wins(tmp_path: Path) -> None:
    _cache(tmp_path, "1", 70, _entry("a.sav"))
    _cache(tmp_path, "2", 70, _entry("a.sav", "0"))
    assert cloud_status(tmp_path, 70)[0] is CloudStatus.UNKNOWN


def test_save_folders_lists_every_user(tmp_path: Path) -> None:
    a = _cache(tmp_path, "1", 70, _entry("a.sav"))
    b = _cache(tmp_path, "2", 70)
    assert sorted(save_folders(tmp_path, 70)) == sorted([a, b])


@pytest.mark.parametrize(
    ("status_entries", "expected"),
    [((_entry("a"),), "云存档已同步"), ((), "没有云存档")],
)
def test_uninstall_item_caveat_mentions_cloud_and_redownload(
    make_ctx: MakeCtx,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    status_entries: tuple[str, ...],
    expected: str,
) -> None:
    from cryospace.sources.uninstall import UninstallCandidateSource

    root = tmp_path / "Steam"
    _cache(root, "1", 70, *status_entries)
    game = steam.SteamGame(
        70,
        "G",
        Path("E:\\Steam\\steamapps\\common\\G"),
        Path("E:\\Steam"),
        50_000_000_000,
        NOW - timedelta(days=90),
    )
    monkeypatch.setattr(steam, "load_games", lambda r: [game])
    [item] = UninstallCandidateSource().scan(make_ctx(drive="E", steam_root=root))
    assert item.caveat is not None
    assert expected in item.caveat.zh
    assert "按 100 Mbps 估算" in item.caveat.zh
    assert "67 分钟" in item.caveat.zh  # 50 GB at 100 Mbit/s = 4000 s ≈ 67 min
    assert item.paths == ()
