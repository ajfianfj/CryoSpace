from __future__ import annotations

import os
import time
from datetime import UTC, datetime
from pathlib import Path

from conftest import FakeRunner
from test_compress_targets import _program

from cryospace import win32
from cryospace.compress.state import Entry, State
from cryospace.guard import check, emergency, task
from cryospace.model import CommandResult
from cryospace.settings import Settings

GB = 1_000_000_000
GIB = 1 << 30
NOW = datetime(2026, 11, 30, tzinfo=UTC)


# --- emergency space ---------------------------------------------------------------


def test_emergency_file_really_takes_space(tmp_path: Path) -> None:
    f = tmp_path / "emergency-space.bin"
    assert emergency.ensure_emergency_file(f, free=100 * GB)
    allocated = win32.allocated_size(f)
    assert allocated is not None and allocated >= GIB
    assert emergency.ensure_emergency_file(f, free=100 * GB)  # idempotent
    freed = emergency.release_emergency_file(f)
    assert freed >= GIB and not f.exists()


def test_emergency_file_not_created_when_space_is_short(tmp_path: Path) -> None:
    f = tmp_path / "emergency-space.bin"
    assert not emergency.ensure_emergency_file(f, free=GIB + 4 * GB)
    assert not f.exists()


def test_release_without_file_frees_nothing(tmp_path: Path) -> None:
    assert emergency.release_emergency_file(tmp_path / "none.bin") == 0


# --- scheduled tasks -------------------------------------------------------------------


def _calls(runner: FakeRunner) -> list[list[str]]:
    return [[Path(exe).stem.lower(), *args] for exe, args in runner.calls]


def test_install_daily_is_user_level() -> None:
    runner = FakeRunner({"schtasks": CommandResult(0, "")})
    assert task.install_daily('"C:\\x\\CryoSpace.exe" _guard', runner)
    [call] = _calls(runner)
    assert call[:3] == ["schtasks", "/Create", "/SC"] and "DAILY" in call
    assert task.DAILY in call and "/F" in call
    assert "/RL" not in call and "HIGHEST" not in call  # never elevated
    assert Path(runner.calls[0][0]).is_absolute()


def test_hourly_on_and_off() -> None:
    runner = FakeRunner({"schtasks": CommandResult(0, "")})
    task.set_hourly('"x" _guard', True, runner)
    task.set_hourly('"x" _guard', False, runner)
    on, off = _calls(runner)
    assert "HOURLY" in on and task.HOURLY in on
    assert off[1] == "/Delete" and task.HOURLY in off


def test_installed_and_uninstall() -> None:
    runner = FakeRunner({"schtasks": CommandResult(0, "")})
    assert task.installed(runner) == {task.DAILY: True, task.HOURLY: True}
    task.uninstall(runner)
    assert [c[1] for c in _calls(runner)[-2:]] == ["/Delete", "/Delete"]
    assert task.installed(FakeRunner()) == {task.DAILY: False, task.HOURLY: False}


# --- the daily check -------------------------------------------------------------------


class World:
    def __init__(self, tmp_path: Path, free: int) -> None:
        self.free = free
        self.state = State(tmp_path / "c.json")
        self.settings = Settings(path=tmp_path / "s.json")
        self.hourly: list[bool] = []
        self.notes: list[str] = []
        self.compressed: list[Path] = []

    def env(self, programs: list[Path], admin_programs: list[Path] | None = None) -> check.GuardEnv:
        def compress(folder: Path) -> int:
            self.compressed.append(folder)
            self.free += 3 * GB
            return 3 * GB

        return check.GuardEnv(
            free=lambda: self.free,
            state=self.state,
            settings=self.settings,
            user_programs=lambda: programs,
            admin_programs=lambda: admin_programs or [],
            compress=compress,
            set_hourly=self.hourly.append,
            notify=self.notes.append,
            ensure_emergency=lambda free: True,
            current_size=lambda p: 10 * GB,
        )


def test_plenty_of_space_does_nothing(tmp_path: Path) -> None:
    w = World(tmp_path, free=50 * GB)
    report = check.run_guard(w.env([_program(tmp_path / "Local" / "Programs" / "A")]))
    assert not report.low and w.compressed == [] and w.hourly == [False] and w.notes == []


def test_low_space_recompresses_grown_then_least_recently_used(tmp_path: Path) -> None:
    progs = tmp_path / "Local" / "Programs"
    grown = _program(progs / "Grown")
    old, recent = _program(progs / "Old"), _program(progs / "Recent")
    t = time.time()
    os.utime(old / "app.exe", (t - 90 * 86400, t - 90 * 86400))
    os.utime(recent / "app.exe", (t, t))
    w = World(tmp_path, free=2 * GB)  # line = margin 6 G + 5 G = 11 G
    w.state.record(Entry(f"soft:{grown}", str(grown), "XPRESS16K", 10 * GB, 4 * GB, NOW))
    report = check.run_guard(w.env([recent, old, grown]))
    assert report.low and w.hourly == [True]
    assert w.compressed == [grown, old, recent]  # grown first, then oldest use first
    assert report.free_after == 11 * GB  # 2 + 3 × 3: back on the line, so no notification
    assert w.notes == []


def test_stops_once_above_the_line(tmp_path: Path) -> None:
    progs = tmp_path / "Local" / "Programs"
    a, b = _program(progs / "A"), _program(progs / "B")
    w = World(tmp_path, free=4 * GB)  # line 5 G: one program (3 G) is enough
    check.run_guard(w.env([a, b]))
    assert len(w.compressed) == 1
    assert w.notes == []


def test_admin_programs_are_only_notified(tmp_path: Path) -> None:
    admin = _program(tmp_path / "Program Files" / "Big")
    w = World(tmp_path, free=1 * GB)
    check.run_guard(w.env([], admin_programs=[admin]))
    assert w.compressed == []
    assert w.notes and "CryoSpace" in w.notes[0]


def test_margin_switch_off_lowers_the_line(tmp_path: Path) -> None:
    w = World(tmp_path, free=6 * GB)
    w.state.record(Entry("soft:X", "X", "XPRESS16K", 20 * GB, 5 * GB, NOW))
    w.settings.rebound_margin = False
    assert not check.run_guard(w.env([])).low  # line is just 5 G


def test_already_compressed_programs_are_not_redone(tmp_path: Path) -> None:
    progs = tmp_path / "Local" / "Programs"
    done = _program(progs / "Done")
    w = World(tmp_path, free=1 * GB)
    w.state.record(Entry(f"soft:{done}", str(done), "XPRESS16K", 10 * GB, 9_000_000_000, NOW))
    env = w.env([done])
    env.current_size = lambda p: 9_000_000_000  # not grown
    check.run_guard(env)
    assert w.compressed == []
