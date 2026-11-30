from __future__ import annotations

import hashlib
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from cryospace import steam, win32, wof
from cryospace.compress import games, software
from cryospace.compress.bench import BenchReport, BenchResult, NotEnoughSpace
from cryospace.compress.state import State
from cryospace.wof import Algo

NOW = datetime(2026, 11, 30, tzinfo=UTC)
DATA = b"program file contents that compress nicely\n" * 50_000


def _program(root: Path) -> Path:
    for name in ("app.exe", "core.dll", "res/strings.dat"):
        f = root / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(DATA)
    return root


def _hash(root: Path) -> dict[str, str]:
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in root.rglob("*")
        if p.is_file()
    }


def test_running_processes_include_this_python() -> None:
    running = win32.running_exe_paths()
    assert os.path.normcase(os.path.abspath(sys.executable)) in running


# --- software ----------------------------------------------------------------------


def test_faster_mode_compresses_with_xpress16k_and_records(tmp_path: Path) -> None:
    folder = _program(tmp_path / "Programs" / "Tool")
    before = _hash(folder)
    state = State(tmp_path / "c.json")
    result = software.compress_program(folder, "faster", state, running=set(), now=NOW)
    assert result.outcome == "compressed" and result.algo is Algo.XPRESS16K
    assert _hash(folder) == before
    assert wof.file_algo(folder / "core.dll") is Algo.XPRESS16K
    entry = state.entries[f"soft:{folder}"]
    assert entry.compressed_bytes < entry.original_bytes


def test_smaller_mode_uses_bench_choice(tmp_path: Path) -> None:
    folder = _program(tmp_path / "Tool")
    fake = BenchReport(
        1_000_000_000,
        1.0,
        {Algo.LZX: BenchResult(0.6, 0.3, 1.3), Algo.XPRESS16K: BenchResult(0.5, -0.1, 0.9)},
    )
    result = software.compress_program(
        folder, "smaller", State(tmp_path / "c.json"), set(), now=NOW, bench_fn=lambda *a, **k: fake
    )
    assert result.algo is Algo.LZX  # 0.4 s/GB extra on a tiny program


def test_smaller_mode_without_space_for_bench_uses_xpress16k(tmp_path: Path) -> None:
    folder = _program(tmp_path / "Tool")

    def no_space(*a: object, **k: object) -> BenchReport:
        raise NotEnoughSpace("full")

    result = software.compress_program(
        folder, "smaller", State(tmp_path / "c.json"), set(), now=NOW, bench_fn=no_space
    )
    assert result.algo is Algo.XPRESS16K


def test_running_program_and_never_override_are_skipped(tmp_path: Path) -> None:
    folder = _program(tmp_path / "Tool")
    state = State(tmp_path / "c.json")
    running = {os.path.normcase(str(folder / "app.exe"))}
    assert software.compress_program(folder, "faster", state, running, now=NOW).outcome == (
        "skipped_running"
    )
    assert software.compress_program(folder, "never", state, set(), now=NOW).outcome == (
        "skipped_never"
    )
    assert wof.file_algo(folder / "core.dll") is None
    assert state.entries == {}


def test_decompress_program_removes_entry(tmp_path: Path) -> None:
    folder = _program(tmp_path / "Tool")
    state = State(tmp_path / "c.json")
    software.compress_program(folder, "faster", state, set(), now=NOW)
    software.decompress_target(f"soft:{folder}", state)
    assert wof.file_algo(folder / "core.dll") is None
    assert state.entries == {}


# --- games ---------------------------------------------------------------------------


def _game(tmp_path: Path, flags: str = "4") -> steam.SteamGame:
    lib = tmp_path / "Steam"
    install = _program(lib / "steamapps" / "common" / "G")
    (lib / "steamapps" / "appmanifest_70.acf").write_text(
        f'"AppState" {{ "appid" "70" "StateFlags" "{flags}" }}', encoding="utf-8"
    )
    return steam.SteamGame(70, "G", install, lib, 1, None)


def _report(saving: float, slowdown: float) -> BenchReport:
    return BenchReport(10, 1.0, {Algo.XPRESS16K: BenchResult(saving, slowdown, 1.0)})


def test_game_compressed_when_bench_allows(tmp_path: Path) -> None:
    g = _game(tmp_path)
    before = _hash(g.install_path)
    state = State(tmp_path / "c.json")
    result = games.compress_game(
        g,
        "faster",
        state,
        set(),
        now=NOW,
        bench_fn=lambda *a, **k: _report(0.4, 0.01),
        recheck=lambda paths: 1.0,
    )
    assert result.outcome == "compressed" and result.algo is Algo.XPRESS16K
    assert _hash(g.install_path) == before
    assert "game:70" in state.entries


@pytest.mark.parametrize(
    ("report", "outcome"),
    [(_report(0.02, 0.0), "skipped_low_saving"), (_report(0.4, 0.2), "skipped_low_saving")],
)
def test_game_skipped_when_saving_low_or_too_slow(
    tmp_path: Path, report: BenchReport, outcome: str
) -> None:
    g = _game(tmp_path)
    result = games.compress_game(
        g,
        "faster",
        State(tmp_path / "c.json"),
        set(),
        now=NOW,
        bench_fn=lambda *a, **k: report,
        recheck=lambda p: 1.0,
    )
    assert result.outcome == outcome
    assert wof.file_algo(g.install_path / "core.dll") is None


def test_game_updating_or_running_skipped(tmp_path: Path) -> None:
    g = _game(tmp_path, flags="1026")
    assert games.compress_game(
        g,
        "faster",
        State(tmp_path / "c.json"),
        set(),
        now=NOW,
        bench_fn=lambda *a, **k: _report(0.4, 0.0),
    ).outcome == ("skipped_updating")
    g2 = _game(tmp_path / "b")
    running = {os.path.normcase(str(g2.install_path / "app.exe"))}
    assert games.compress_game(
        g2,
        "faster",
        State(tmp_path / "c.json"),
        running,
        now=NOW,
        bench_fn=lambda *a, **k: _report(0.4, 0.0),
    ).outcome == ("skipped_running")


def test_game_reverted_when_recheck_too_slow(tmp_path: Path) -> None:
    g = _game(tmp_path)
    before = _hash(g.install_path)
    state = State(tmp_path / "c.json")
    times = iter([1.0, 1.2])  # before, after compression: 20% slower > 5% + 2
    result = games.compress_game(
        g,
        "faster",
        state,
        set(),
        now=NOW,
        bench_fn=lambda *a, **k: _report(0.4, 0.01),
        recheck=lambda paths: next(times),
    )
    assert result.outcome == "reverted_slow"
    assert wof.file_algo(g.install_path / "core.dll") is None
    assert _hash(g.install_path) == before
    assert state.entries == {}
