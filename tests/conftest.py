from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")  # GUI tests never open windows
import tempfile as _tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from cryospace import win32
from cryospace.model import CommandResult, ScanContext

NOW = datetime(2026, 11, 14, 12, 0, tzinfo=UTC)


@dataclass
class FakeRunner:
    """Returns scripted results keyed by executable name (lower-case, no extension)."""

    results: dict[str, CommandResult] = field(default_factory=dict)
    calls: list[tuple[str, list[str]]] = field(default_factory=list)

    def run(self, exe: str, args: Sequence[str], timeout: float) -> CommandResult:
        self.calls.append((exe, list(args)))
        key = Path(exe).stem.lower()
        return self.results.get(key, CommandResult(1, ""))


def write_file(
    path: Path,
    size: int,
    age: timedelta = timedelta(days=30),
    created_age: timedelta | None = None,
) -> Path:
    """Create a file whose modification time is ``age`` ago and creation time
    ``created_age`` ago (defaults to ``age``)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as f:
        f.write(b"x" * size)
    now = datetime.now(UTC)
    modified = (now - age).timestamp()
    created = (now - (age if created_age is None else created_age)).timestamp()
    os.utime(path, (modified, modified))
    win32.set_times(path, created=created, modified=modified)
    return path


MakeCtx = Callable[..., ScanContext]


@pytest.fixture
def fake_env(tmp_path: Path) -> dict[str, str]:
    base = tmp_path / "machine"
    env = {
        "TEMP": str(base / "Temp"),
        "LOCALAPPDATA": str(base / "Local"),
        "APPDATA": str(base / "Roaming"),
        "PROGRAMDATA": str(base / "ProgramData"),
        "WINDIR": str(base / "Windows"),
        "SYSTEMDRIVE": str(base / "sysdrive"),
        "PROGRAMFILES": str(base / "Program Files"),
        "PROGRAMFILES(X86)": str(base / "Program Files (x86)"),
    }
    for v in env.values():
        Path(v).mkdir(parents=True, exist_ok=True)
    return env


@pytest.fixture
def make_ctx(fake_env: dict[str, str], tmp_path: Path) -> MakeCtx:
    drive = tmp_path.drive[:1].upper()

    def make(**overrides: Any) -> ScanContext:
        values: dict[str, Any] = {
            "drive": drive,
            "env": fake_env,
            "is_elevated": False,
            "runner": FakeRunner(),
            "now": NOW,
            "steam_root": None,
            "total_ram": 16_000_000_000,
        }
        values.update(overrides)
        return ScanContext(**values)

    return make


# --- Safety net: tests must never touch the developer's real files --------------------
#
# 2026-11-30: a test once ran the real "compress installed software" action against the
# real Program Files / AppData\Programs. Everything that compresses, decompresses or
# deletes now refuses any path outside the temp folder, and every place CryoSpace keeps
# its own data points into the test's temp folder.


_TEMP_ROOT = os.path.normcase(os.path.realpath(_tempfile.gettempdir()))


def _mover_copy() -> Callable[..., None]:
    from cryospace.transfer import mover

    return mover._copy_tree


_REAL_COPY_TREE = _mover_copy()


def _inside_temp(path: object) -> bool:
    raw = str(path)
    if raw.startswith("\\\\?\\"):
        raw = raw[4:]
    real = os.path.normcase(os.path.realpath(raw))
    return real == _TEMP_ROOT or real.startswith(_TEMP_ROOT + os.sep)


def _guarded(fn: Callable[..., Any], what: str) -> Callable[..., Any]:
    def wrapper(path: Any, *args: Any, **kwargs: Any) -> Any:
        if not _inside_temp(path):
            raise AssertionError(f"test tried to {what} a real file: {path}")
        return fn(path, *args, **kwargs)

    return wrapper


@pytest.fixture(autouse=True)
def _never_touch_real_files(
    monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory
) -> None:
    from cryospace import settings, wof
    from cryospace.clean import executor, files, history, uninstall
    from cryospace.compress import state

    monkeypatch.setattr(wof, "compress_file", _guarded(wof.compress_file, "compress"))
    monkeypatch.setattr(wof, "decompress_file", _guarded(wof.decompress_file, "decompress"))
    monkeypatch.setattr(files, "_unlink", _guarded(files._unlink, "delete"))
    monkeypatch.setattr(files, "_rmdir", _guarded(files._rmdir, "remove"))
    _guard_mover(monkeypatch)

    home = tmp_path_factory.mktemp("isolated-home")
    local = home / "AppData" / "Local"
    local.mkdir(parents=True)
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setenv("USERPROFILE", str(home))
    _block_real_effects(monkeypatch)
    monkeypatch.setattr(state, "default_path", lambda: local / "CryoSpace" / "compressed.json")
    monkeypatch.setattr(settings, "default_path", lambda: local / "CryoSpace" / "settings.json")
    monkeypatch.setattr(history, "default_path", lambda: local / "CryoSpace" / "history.jsonl")
    from cryospace.transfer import mover

    monkeypatch.setattr(mover, "default_path", lambda: local / "CryoSpace" / "transfers.json")
    monkeypatch.setattr(executor, "default_workdir", lambda: local / "CryoSpace" / "runs" / "t")
    monkeypatch.setattr(uninstall, "default_backup_root", lambda: home / "Documents" / "bk")


def real_copy_tree() -> Callable[..., None]:
    """The mover's real robocopy step, for tests that give it a fake runner."""
    return _REAL_COPY_TREE


def _guard_mover(monkeypatch: pytest.MonkeyPatch) -> None:
    """Moving folders: every step that changes the disk stays inside the temp folder, and
    robocopy is replaced by a plain copy (the real tool runs only on copies, by hand)."""
    import shutil

    from cryospace.transfer import acl, mover

    def both(fn: Callable[..., Any], what: str) -> Callable[..., Any]:
        def wrapper(a: Any, b: Any) -> Any:
            for path in (a, b):
                if not _inside_temp(path):
                    raise AssertionError(f"test tried to {what} a real folder: {path}")
            return fn(a, b)

        return wrapper

    def copy_tree(src: Any, dst: Any, runner: Any = None) -> None:
        if not _inside_temp(dst):
            raise AssertionError(f"test tried to copy into a real folder: {dst}")

        def links(folder: str, names: list[str]) -> list[str]:  # robocopy /XJ skips them
            return [n for n in names if mover.is_link(os.path.join(folder, n))]

        shutil.copytree(src, dst, ignore=links)
        acl.copy_permissions(src, dst)

    monkeypatch.setattr(mover, "_copy_tree", copy_tree)
    monkeypatch.setattr(acl, "set_dacl", _guarded(acl.set_dacl, "change the permissions of"))
    monkeypatch.setattr(mover, "_rename", both(mover._rename, "rename"))
    monkeypatch.setattr(mover, "_make_junction", both(mover._make_junction, "link"))
    monkeypatch.setattr(mover, "_remove_junction", _guarded(mover._remove_junction, "unlink"))
    monkeypatch.setattr(mover, "_unlink", _guarded(mover._unlink, "delete"))
    monkeypatch.setattr(mover, "_rmdir", _guarded(mover._rmdir, "remove"))
    # The folders that hold moved things are never made on a real drive, and "may I write
    # here?" is only ever tried inside the temp folder.
    from cryospace.transfer import service

    def no_real_root(target: str, *, admin: bool = False) -> Path:
        raise AssertionError(f"test asked for the real moved-things folder on {target}:")

    monkeypatch.setattr(service, "root_path", no_real_root)
    monkeypatch.setattr(service, "_probe", _guarded(service._probe, "probe"))


def _refuse(what: str) -> Callable[..., Any]:
    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError(f"test tried to use a real {what}")

    return refuse


def _block_real_effects(monkeypatch: pytest.MonkeyPatch) -> None:
    """Real programs (DISM, powercfg, schtasks…), UAC, restore points and notifications are
    refused in tests. Python itself may still be started (timeout tests)."""
    import sys

    from cryospace import cli, model, win32
    from cryospace.compress import bench
    from cryospace.guard import check, task

    real_run = model.ProcessCommandRunner.run

    def guarded_run(self: Any, exe: str, args: Any, timeout: float) -> Any:
        if os.path.normcase(exe) != os.path.normcase(sys.executable):
            raise AssertionError(f"test tried to run a real program: {exe}")
        return real_run(self, exe, args, timeout)

    monkeypatch.setattr(model.ProcessCommandRunner, "run", guarded_run)
    monkeypatch.setattr(cli, "launcher", _refuse("UAC prompt"))
    monkeypatch.setattr(win32, "remove_restore_point", _refuse("restore point removal"))
    monkeypatch.setattr(check, "toast", _refuse("notification"))
    monkeypatch.setattr(cli, "prepare_protection", lambda lang: None)

    real_installed = task.installed

    def installed(runner: Any = None) -> dict[str, bool]:
        if runner is None:
            return {task.DAILY: False, task.HOURLY: False}
        return real_installed(runner)

    monkeypatch.setattr(task, "installed", installed)
    real_bench = bench.bench

    def guarded_bench(root: Any, algos: Any, work_parent: Any, **kwargs: Any) -> Any:
        if not _inside_temp(work_parent):
            raise AssertionError(f"test tried to benchmark in a real folder: {work_parent}")
        return real_bench(root, algos, work_parent, **kwargs)

    monkeypatch.setattr(bench, "bench", guarded_bench)
    try:
        from cryospace.gui import main_window, worker
    except ImportError:  # GUI extra not installed
        return
    monkeypatch.setattr(main_window.MainWindow, "ask_close", lambda self: True)
    monkeypatch.setattr(main_window.MainWindow, "tell", lambda self, message: None)
    worker.end_exclusive()  # no test inherits another test's running operation
