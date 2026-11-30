import ctypes
import subprocess
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from conftest import write_file

from cryospace.clean.files import delete_old_files
from cryospace.sizer import measure

CUTOFF = (datetime.now(UTC) - timedelta(hours=24)).timestamp()


def test_deletes_old_files_keeps_new(tmp_path: Path) -> None:
    root = tmp_path / "cache"
    write_file(root / "old.bin", 5000)
    write_file(root / "sub" / "old2.bin", 5000)
    write_file(root / "new.bin", 5000, age=timedelta(0))
    result = delete_old_files(root, CUTOFF)
    assert result.deleted_files == 2
    assert result.refused is None
    assert not (root / "old.bin").exists()
    assert (root / "new.bin").exists()


def test_new_birthtime_old_mtime_kept(tmp_path: Path) -> None:
    root = tmp_path / "cache"
    f = write_file(root / "unpacked.bin", 5000, age=timedelta(days=5), created_age=timedelta(0))
    assert delete_old_files(root, CUTOFF).deleted_files == 0
    assert f.exists()


def test_junction_target_untouched(tmp_path: Path) -> None:
    root = tmp_path / "cache"
    keep = write_file(tmp_path / "outside" / "keep.txt", 100)
    root.mkdir()
    subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(root / "link"), str(tmp_path / "outside")],
        check=True,
        capture_output=True,
    )
    delete_old_files(root, None)
    assert keep.exists()


def test_root_itself_kept_and_empty_subdirs_removed(tmp_path: Path) -> None:
    root = tmp_path / "cache"
    write_file(root / "a" / "b" / "old.bin", 10)
    write_file(root / "keep" / "new.bin", 10, age=timedelta(0))
    delete_old_files(root, CUTOFF)
    assert root.is_dir()
    assert not (root / "a").exists()
    assert (root / "keep" / "new.bin").exists()


@pytest.fixture
def locked_file(tmp_path: Path) -> Iterator[Path]:
    path = write_file(tmp_path / "cache" / "locked.bin", 100)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = ctypes.c_void_p
    handle = kernel32.CreateFileW(str(path), 0x80000000, 0, None, 3, 0x80, None)
    assert handle not in (None, ctypes.c_void_p(-1).value)
    yield path
    kernel32.CloseHandle(ctypes.c_void_p(handle))


def test_locked_file_is_skipped(tmp_path: Path, locked_file: Path) -> None:
    other = write_file(tmp_path / "cache" / "other.bin", 100)
    result = delete_old_files(tmp_path / "cache", None)
    assert result.skipped_files == 1
    assert result.deleted_files == 1
    assert not other.exists()


def test_freed_bytes_matches_measure(tmp_path: Path) -> None:
    root = tmp_path / "cache"
    for i in range(5):
        write_file(root / f"d{i}" / "f.bin", 3000 * (i + 1))
    before = measure(root).bytes
    assert delete_old_files(root, None).freed_bytes == before


def test_guard_refusal_touches_nothing(tmp_path: Path) -> None:
    lib = tmp_path / "Steam"
    f = write_file(lib / "steamapps" / "common" / "Game" / "x.pak", 100)
    result = delete_old_files(lib / "steamapps" / "common" / "Game", None, steam_libraries=[lib])
    assert result.refused == "inside game folder"
    assert f.exists()
