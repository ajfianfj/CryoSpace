"""Regression tests for the phase-4 final review."""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from test_compress_targets import DATA, _game, _program
from test_protect import World

from cryospace import cli, wof
from cryospace.compress import bench, games, software
from cryospace.compress.bench import BenchReport, BenchResult
from cryospace.compress.state import Entry, State
from cryospace.compress.tree import compress_tree
from cryospace.guard import check
from cryospace.model import ProcessCommandRunner
from cryospace.settings import Settings
from cryospace.wof import Algo

GB = 1_000_000_000
ORIGINAL_PREPARE = cli.prepare_protection
NOW = datetime(2026, 12, 1, tzinfo=UTC)


def _report(saving: float = 0.4, slowdown: float = 0.0) -> BenchReport:
    return BenchReport(10, 1.0, {Algo.XPRESS16K: BenchResult(saving, slowdown, 1.0)})


# I1 — re-compressing keeps the original size (rebound margin) ---------------------------


def test_recompress_keeps_rebound_margin(tmp_path: Path) -> None:
    folder = _program(tmp_path / "Tool")
    state = State(tmp_path / "c.json")
    software.compress_program(folder, "faster", state, set(), now=NOW)
    margin = state.rebound_margin()
    assert margin > 0
    software.compress_program(folder, "faster", state, set(), now=NOW)
    assert state.rebound_margin() == margin


# I2 — a failed decompress keeps the record ------------------------------------------


@pytest.fixture
def held_open(tmp_path: Path) -> Iterator[tuple[Path, State]]:
    import ctypes

    folder = _program(tmp_path / "Tool")
    state = State(tmp_path / "c.json")
    software.compress_program(folder, "faster", state, set(), now=NOW)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = ctypes.c_void_p
    h = k32.CreateFileW(str(folder / "core.dll"), 0x80000000, 1, None, 3, 0x80, None)
    yield folder, state
    k32.CloseHandle(ctypes.c_void_p(h))


def test_failed_decompress_keeps_record(held_open: tuple[Path, State]) -> None:
    folder, state = held_open
    result = software.decompress_target(software.soft_key(folder), state)
    assert result is not None and result.outcome == "partial"
    assert software.soft_key(folder) in state.entries


# I3 — the guard's safety line only counts the system drive --------------------------


def test_guard_line_ignores_other_drives(tmp_path: Path) -> None:
    w = World(tmp_path, free=8 * GB)
    w.state.record(Entry("game:7", "D:\\Games\\G", "LZX", 80 * GB, 20 * GB, NOW))
    env = w.env([])
    env.drive = "C"
    assert not check.run_guard(env).low  # 60 G on D: doesn't raise C:'s 5 G line


# I4 — a game is always recorded once compression started ----------------------------


def test_game_recorded_even_if_recheck_fails(tmp_path: Path) -> None:
    g = _game(tmp_path)
    state = State(tmp_path / "c.json")
    calls = iter([1.0])

    def flaky(paths: Any) -> float:
        try:
            return next(calls)
        except StopIteration:
            raise OSError(32, "in use") from None

    result = games.compress_game(
        g, "faster", state, set(), now=NOW, bench_fn=lambda *a, **k: _report(), recheck=flaky
    )
    assert result.outcome == "compressed"
    assert "game:70" in state.entries


def test_game_recorded_if_interrupted_while_compressing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    g = _game(tmp_path)
    state = State(tmp_path / "c.json")

    def boom(*a: object, **k: object) -> object:
        raise KeyboardInterrupt

    monkeypatch.setattr(games, "compress_tree", boom)
    with pytest.raises(KeyboardInterrupt):
        games.compress_game(
            g,
            "faster",
            state,
            set(),
            now=NOW,
            bench_fn=lambda *a, **k: _report(),
            recheck=lambda p: 1.0,
        )
    assert "game:70" in State.load(tmp_path / "c.json").entries


# I5 — the re-check only reads small files, median of 3 ---------------------------------


def test_recheck_sample_skips_huge_files(tmp_path: Path) -> None:
    g = _game(tmp_path)
    big = g.install_path / "huge.pak"
    with open(big, "wb") as f:
        f.truncate(games.RECHECK_MAX_FILE + 1)
    sample = games.recheck_sample(g.install_path)
    assert big not in sample and sample


# I6 — the test safety net covers processes, UAC, restore points, toast, profile --------


def test_real_processes_and_uac_are_blocked() -> None:
    with pytest.raises(AssertionError, match="real"):
        ProcessCommandRunner().run("C:\\Windows\\System32\\powercfg.exe", ["/a"], 5)
    with pytest.raises(AssertionError, match="real"):
        cli.launcher(["_execute-plan", "a", "b", "c"])
    from cryospace import win32

    with pytest.raises(AssertionError, match="real"):
        win32.remove_restore_point(1)
    with pytest.raises(AssertionError, match="real"):
        check.toast("x")
    assert "isolated" in os.environ["USERPROFILE"]


def test_python_subprocesses_are_still_allowed() -> None:
    r = ProcessCommandRunner().run(sys.executable, ["-c", "print(1)"], 30)
    assert r.ok


# I7 — the emergency space is always on in normal use --------------------------------


def test_double_click_creates_emergency_space_and_offers_protection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from cryospace.guard import emergency

    made: list[bool] = []
    asked: list[str] = []

    def ensure(path: object = None, free: object = None) -> bool:
        made.append(True)
        return True

    monkeypatch.setattr(cli, "prepare_protection", ORIGINAL_PREPARE)
    monkeypatch.setattr(emergency, "ensure_emergency_file", ensure)
    monkeypatch.setattr(cli, "system_free", lambda: 50 * GB)
    monkeypatch.setattr(cli, "offer_protection", asked.append)
    cli.prepare_protection("zh")
    assert made == [True] and asked == ["zh"]


def test_protection_offered_only_once(monkeypatch: pytest.MonkeyPatch) -> None:
    from cryospace.guard import task

    installed: list[str] = []

    def install(cmd: str, runner: object = None) -> bool:
        installed.append(cmd)
        return True

    monkeypatch.setattr(task, "install_daily", install)
    answers = iter(["y"])
    monkeypatch.setattr("builtins.input", lambda p="": next(answers))
    cli.offer_protection("zh")
    cli.offer_protection("zh")  # second time: not asked again (input would raise)
    assert len(installed) == 1
    assert Settings.load().protect_asked


# Upgraded minors ----------------------------------------------------------------------


def test_hardlinked_files_are_not_compressed(tmp_path: Path) -> None:
    folder = _program(tmp_path / "Tool")
    outside = tmp_path / "elsewhere.dll"
    os.link(folder / "core.dll", outside)
    compress_tree(folder, Algo.XPRESS16K)
    assert wof.file_algo(outside) is None
    assert wof.file_algo(folder / "core.dll") is None


def test_files_compressed_by_the_user_are_left_alone(tmp_path: Path) -> None:
    folder = _program(tmp_path / "Tool")
    subprocess.run(
        ["compact", "/c", "/exe:lzx", str(folder / "core.dll")], check=True, capture_output=True
    )
    result = compress_tree(folder, Algo.XPRESS16K)
    assert wof.file_algo(folder / "core.dll") is Algo.LZX
    assert result.already >= 1


def test_revert_only_undoes_this_run(tmp_path: Path) -> None:
    g = _game(tmp_path)
    mine = g.install_path / "core.dll"
    subprocess.run(["compact", "/c", "/exe:lzx", str(mine)], check=True, capture_output=True)
    times = iter([1.0, 2.0])
    games.compress_game(
        g,
        "faster",
        State(tmp_path / "c.json"),
        set(),
        now=NOW,
        bench_fn=lambda *a, **k: _report(),
        recheck=lambda p: next(times),
    )
    assert wof.file_algo(mine) is Algo.LZX  # the user's own compression survives the revert
    assert wof.file_algo(g.install_path / "app.exe") is None


@pytest.mark.parametrize(
    "name",
    [
        "Tencent/Weixin",
        "Microsoft OneDrive",
        "Google/GoogleUpdater",
        "Google/Update",
        "dotnet",
        "FACEIT AC",
        "XIGNCODE3",
    ],
)
def test_more_exclusions(name: str) -> None:
    from cryospace.sources.software import SoftwareCompressionEstimateSource

    assert SoftwareCompressionEstimateSource.load_default().is_excluded(name)


def test_bench_sampling_never_follows_junctions(tmp_path: Path) -> None:
    root = tmp_path / "game"
    (root / "data").mkdir(parents=True)
    (root / "data" / "a.dat").write_bytes(DATA)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.dat").write_bytes(DATA)
    subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(root / "link"), str(outside)],
        check=True,
        capture_output=True,
    )
    paths = {s.path for s in bench.sample_files(root)}
    assert all(outside not in p.parents and "link" not in p.parts for p in paths)


def test_emergency_mode_does_not_turn_on_hourly_after_protect_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from cryospace.guard import task

    calls: list[bool] = []
    monkeypatch.setattr(
        task, "installed", lambda runner=None: {task.DAILY: False, task.HOURLY: False}
    )

    def hourly(cmd: str, on: bool, runner: object = None) -> bool:
        calls.append(on)
        return True

    monkeypatch.setattr(task, "set_hourly", hourly)
    cli._set_hourly("cmd", True)
    assert calls == []


def test_settings_save_is_atomic(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    f = tmp_path / "settings.json"
    s = Settings(path=f)
    s.overrides["game:70"] = "never"
    assert s.save()
    real_replace = os.replace

    def torn(src: Any, dst: Any) -> None:
        raise OSError("power cut")

    monkeypatch.setattr(os, "replace", torn)
    s.overrides["game:71"] = "never"
    assert not s.save()
    monkeypatch.setattr(os, "replace", real_replace)
    assert Settings.load(f).overrides == {"game:70": "never"}  # old file intact
