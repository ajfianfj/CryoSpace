"""Regression tests for the older deferred minor findings (phases 1 and 2)."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from conftest import FakeRunner, MakeCtx, write_file

from cryospace.clean.files import delete_old_files
from cryospace.model import CommandResult, ProcessCommandRunner
from cryospace.sources import system
from cryospace.sources.software import SoftwareCompressionEstimateSource


# Restore points are measured on the system volume only, with an absolute PowerShell path.
def test_restore_point_scan_targets_system_volume(make_ctx: MakeCtx) -> None:
    runner = FakeRunner({"powershell": CommandResult(0, "1000\r\n")})
    list(system.RestorePointSource().scan(make_ctx(is_elevated=True, runner=runner)))
    [(exe, args)] = runner.calls
    assert Path(exe).is_absolute() and Path(exe).stem.lower() == "powershell"
    script = args[-1]
    assert "Win32_ShadowStorage" in script
    assert "DriveLetter=" in script and "Volume" in script


def test_component_store_scan_uses_absolute_dism(make_ctx: MakeCtx) -> None:
    runner = FakeRunner({"dism": CommandResult(1, "")})
    list(system.ComponentStoreSource(deep=True).scan(make_ctx(is_elevated=True, runner=runner)))
    [(exe, _)] = runner.calls
    assert Path(exe).is_absolute() and Path(exe).stem.lower() == "dism"


# A timed-out command returns even if a grandchild keeps the output pipe open.
def test_timeout_returns_even_if_grandchild_holds_pipe() -> None:
    code = (
        "import subprocess, sys, time; "
        "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(20)']); "
        "time.sleep(20)"
    )
    start = time.monotonic()
    result = ProcessCommandRunner().run(sys.executable, ["-c", code], timeout=1)
    assert result.timed_out
    assert time.monotonic() - start < 12


# Software that is already compressed is not credited again.
@pytest.fixture
def compressed_program(fake_env: dict[str, str]) -> Iterator[Path]:
    folder = Path(fake_env["PROGRAMFILES"]) / "AlreadySmall"
    f = folder / "app.dll"
    folder.mkdir(parents=True)
    f.write_bytes(b"CryoSpace test data " * 200_000)  # 4 MB, very compressible
    subprocess.run(["compact", "/c", "/exe:xpress16k", str(f)], check=True, capture_output=True)
    yield folder
    subprocess.run(["compact", "/u", "/exe", str(f)], capture_output=True)


def test_already_compressed_software_is_not_counted(
    make_ctx: MakeCtx, fake_env: dict[str, str], compressed_program: Path
) -> None:
    normal = write_file(Path(fake_env["PROGRAMFILES"]) / "Normal" / "app.exe", 1_000_000)
    [item] = SoftwareCompressionEstimateSource.load_default().scan(make_ctx())
    assert item.bytes is not None
    assert item.bytes < 1_000_000  # only the normal program (×0.45), not the compressed one
    assert normal.exists()


# A folder that can't be opened is counted as a skipped folder, not a file.
@pytest.fixture
def locked_subdir(tmp_path: Path) -> Iterator[Path]:
    locked = tmp_path / "cache" / "locked"
    write_file(locked / "x.bin", 10)
    user = os.environ["USERNAME"]
    subprocess.run(
        ["icacls", str(locked), "/deny", f"{user}:(OI)(CI)(RD)"], check=True, capture_output=True
    )
    yield locked
    subprocess.run(["icacls", str(locked), "/remove:d", user], capture_output=True)


def test_unlistable_folder_counts_as_skipped_folder(tmp_path: Path, locked_subdir: Path) -> None:
    write_file(tmp_path / "cache" / "ok.bin", 10)
    result = delete_old_files(tmp_path / "cache", None)
    assert result.skipped_dirs == 1
    assert result.skipped_files == 0
    assert result.deleted_files == 1
