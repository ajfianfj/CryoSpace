"""Decompressing needs the space back: make room by compressing other things first."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from cryospace import steam
from cryospace.compress import room
from cryospace.compress.software import TargetResult
from cryospace.compress.state import Entry, State
from cryospace.settings import Settings

GB = 1_000_000_000
NOW = datetime(2026, 12, 1, tzinfo=UTC)
KEY = "soft:E:\\Apps\\Big"


def _state(tmp_path: Path) -> State:
    state = State(tmp_path / "c.json")
    state.record(Entry(KEY, "E:\\Apps\\Big", "XPRESS16K", 10 * GB, 4 * GB, NOW))  # grows 6 G
    state.save()
    return state


def _run(tmp_path: Path, frees: list[int], made: list[tuple[str, int]]) -> TargetResult | None:
    decompressed: list[str] = []

    def free(drive: str) -> int:
        return frees[0] if len(frees) == 1 else frees.pop(0)

    def make_room(drive: str, need: int, progress: object) -> None:
        made.append((drive, need))

    def decompress(key: str, state: State) -> TargetResult:
        decompressed.append(key)
        return TargetResult(Path("E:\\Apps\\Big"), "decompressed")

    _state(tmp_path)
    result = room.decompress_making_room(
        KEY,
        lambda: State.load(tmp_path / "c.json"),
        free,
        make_room,
        lambda line: None,
        "zh",
        decompress=decompress,
    )
    if result is not None and result.outcome == "decompressed":
        assert decompressed == [KEY]
    else:
        assert decompressed == []
    return result


def test_enough_space_decompresses_right_away(tmp_path: Path) -> None:
    made: list[tuple[str, int]] = []
    result = _run(tmp_path, [50 * GB], made)
    assert result is not None and result.outcome == "decompressed" and made == []


def test_short_space_makes_room_first(tmp_path: Path) -> None:
    made: list[tuple[str, int]] = []
    result = _run(tmp_path, [2 * GB, 9 * GB], made)
    assert made == [("E", 6 * GB + room.HEADROOM)]  # needed free space on E
    assert result is not None and result.outcome == "decompressed"


def test_still_short_after_making_room_refuses_and_says_how_much(tmp_path: Path) -> None:
    made: list[tuple[str, int]] = []
    result = _run(tmp_path, [2 * GB, 3 * GB], made)
    assert made and result is not None and result.outcome == "no_space"
    assert result.after == 6 * GB + room.HEADROOM - 3 * GB  # still missing


def test_unknown_key_is_none(tmp_path: Path) -> None:
    _state(tmp_path)
    assert (
        room.decompress_making_room(
            "soft:nope",
            lambda: State.load(tmp_path / "c.json"),
            lambda d: 0,
            lambda *a: None,
            lambda line: None,
            "zh",
        )
        is None
    )


def test_candidates_on_the_drive_not_whitelisted_not_compressed(tmp_path: Path) -> None:
    state = _state(tmp_path)
    settings = Settings(path=tmp_path / "s.json")
    settings.overrides = {"game:2": "never", "folder:E:\\白名单": "never"}
    games = [
        steam.SteamGame(1, "G1", Path("E:\\Steam\\G1"), Path("E:\\Steam"), 9 * GB, None),
        steam.SteamGame(2, "G2", Path("E:\\Steam\\G2"), Path("E:\\Steam"), 9 * GB, None),
        steam.SteamGame(3, "G3", Path("C:\\Steam\\G3"), Path("C:\\Steam"), 9 * GB, None),
    ]
    extra = [Path("E:\\资料"), Path("E:\\白名单"), Path("D:\\素材")]
    programs = [Path("E:\\Apps\\Big"), Path("E:\\Apps\\Small"), Path("C:\\Program Files\\X")]
    cands = room.room_candidates("E", settings, state, extra, games, programs)
    assert [(c.kind, c.key) for c in cands] == [
        ("folder", "folder:E:\\资料"),
        ("game", "game:1"),
        ("software", "soft:E:\\Apps\\Small"),  # Big is already compressed
    ]
