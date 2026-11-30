from datetime import UTC, datetime
from pathlib import Path

import pytest

from cryospace.compress.state import Entry, State
from cryospace.settings import Settings

GB = 1_000_000_000
NOW = datetime(2026, 11, 30, tzinfo=UTC)


def _entry(key: str, original: int, compressed: int, path: str = "C:\\x") -> Entry:
    return Entry(key, path, "XPRESS16K", original, compressed, NOW)


def test_state_round_trip_and_margin(tmp_path: Path) -> None:
    f = tmp_path / "compressed.json"
    state = State(f)
    state.record(_entry("soft:C:\\A", 10 * GB, 4 * GB))
    state.record(_entry("game:70", 20 * GB, 18 * GB))
    state.save()
    again = State.load(f)
    assert [e.key for e in again.entries.values()] == ["soft:C:\\A", "game:70"]
    assert again.rebound_margin() == 8 * GB
    again.remove("game:70")
    assert again.rebound_margin() == 6 * GB


def test_record_replaces_same_key(tmp_path: Path) -> None:
    state = State(tmp_path / "c.json")
    state.record(_entry("game:70", 20 * GB, 18 * GB))
    state.record(_entry("game:70", 20 * GB, 10 * GB))
    assert state.rebound_margin() == 10 * GB


@pytest.mark.parametrize("content", ["{broken", "[1, 2]", '{"entries": [{"key": 1}]}', ""])
def test_corrupt_state_is_empty(tmp_path: Path, content: str) -> None:
    f = tmp_path / "compressed.json"
    f.write_text(content, encoding="utf-8")
    assert State.load(f).entries == {}


def test_missing_state_is_empty(tmp_path: Path) -> None:
    assert State.load(tmp_path / "none.json").entries == {}


def test_grown_detection(tmp_path: Path) -> None:
    state = State(tmp_path / "c.json")
    state.record(_entry("a", 10 * GB, 4 * GB, "A"))
    state.record(_entry("b", 10 * GB, 4 * GB, "B"))
    sizes = {"A": 4 * GB + 10_000_000, "B": 6 * GB}  # B grew after an update
    assert [e.key for e in state.grown(lambda p: sizes[p])] == ["b"]


def test_save_failure_does_not_raise(tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("x")
    state = State(blocker / "sub" / "c.json")  # parent is a file: can't create
    state.record(_entry("a", 1, 0))
    assert state.save() is False


def test_settings_defaults_overrides_and_round_trip(tmp_path: Path) -> None:
    f = tmp_path / "settings.json"
    s = Settings.load(f)
    assert s.mode == "faster" and s.rebound_margin is True and s.overrides == {}
    s.mode = "smaller"
    s.overrides["game:70"] = "never"
    s.overrides["soft:C:\\VSCode"] = "faster"
    assert s.save()
    again = Settings.load(f)
    assert again.mode_for("game:70") == "never"
    assert again.mode_for("soft:C:\\VSCode") == "faster"
    assert again.mode_for("game:71") == "smaller"


@pytest.mark.parametrize(
    "content", ["{bad", '{"mode": "fastest"}', '{"overrides": {"a": "sometimes"}}', "[]"]
)
def test_bad_settings_fall_back_to_defaults(tmp_path: Path, content: str) -> None:
    f = tmp_path / "settings.json"
    f.write_text(content, encoding="utf-8")
    s = Settings.load(f)
    assert s.mode in ("faster",)
    assert all(v in ("faster", "smaller", "never") for v in s.overrides.values())
