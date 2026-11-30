import ctypes
import hashlib
import os
import stat
from collections.abc import Iterator
from pathlib import Path

import pytest

from cryospace import win32, wof
from cryospace.wof import Algo, FileOutcome

COMPRESSIBLE = b"CryoSpace transparent compression test line\r\n" * 100_000  # ~4.5 MB


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _make(path: Path, data: bytes = COMPRESSIBLE) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


@pytest.mark.parametrize("algo", [Algo.XPRESS4K, Algo.XPRESS8K, Algo.XPRESS16K, Algo.LZX])
def test_round_trip_keeps_content_and_reports_algo(tmp_path: Path, algo: Algo) -> None:
    f = _make(tmp_path / "data.bin")
    before = _sha(f)
    assert wof.compress_file(f, algo) is FileOutcome.COMPRESSED
    assert wof.file_algo(f) is algo
    assert _sha(f) == before
    allocated = win32.allocated_size(f)
    assert allocated is not None and allocated < len(COMPRESSIBLE) // 2
    assert wof.decompress_file(f)
    assert wof.file_algo(f) is None
    assert _sha(f) == before


def test_timestamps_kept(tmp_path: Path) -> None:
    f = _make(tmp_path / "t.bin")
    old = 1_700_000_000.0
    os.utime(f, (old, old))
    win32.set_times(f, created=old - 100, modified=old)
    st = os.stat(f)
    assert wof.compress_file(f, Algo.XPRESS16K) is FileOutcome.COMPRESSED
    after = os.stat(f)
    assert after.st_mtime == st.st_mtime
    assert getattr(after, "st_birthtime", after.st_ctime) == getattr(
        st, "st_birthtime", st.st_ctime
    )


def test_random_data_is_not_beneficial(tmp_path: Path) -> None:
    f = _make(tmp_path / "random.bin", os.urandom(1_000_000))
    assert wof.compress_file(f, Algo.XPRESS16K) is FileOutcome.NOT_BENEFICIAL
    assert wof.file_algo(f) is None


def test_read_only_file_is_skipped_and_unchanged(tmp_path: Path) -> None:
    f = _make(tmp_path / "ro.bin")
    os.chmod(f, stat.S_IREAD)
    try:
        assert wof.compress_file(f, Algo.XPRESS16K) is FileOutcome.READ_ONLY
        assert wof.file_algo(f) is None
        assert os.stat(f).st_file_attributes & stat.FILE_ATTRIBUTE_READONLY
    finally:
        os.chmod(f, stat.S_IWRITE)


@pytest.fixture
def open_file(tmp_path: Path) -> Iterator[Path]:
    f = _make(tmp_path / "busy.bin")
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = ctypes.c_void_p
    # Another program has it open for writing (sharing read only).
    handle = kernel32.CreateFileW(str(f), 0x40000000, 1, None, 3, 0x80, None)
    yield f
    kernel32.CloseHandle(ctypes.c_void_p(handle))


def test_file_in_use_is_skipped(open_file: Path) -> None:
    assert wof.compress_file(open_file, Algo.XPRESS16K) is FileOutcome.IN_USE
    assert wof.file_algo(open_file) is None


def test_non_ascii_and_long_path(tmp_path: Path) -> None:
    deep = Path(win32.long_path(tmp_path)) / "项目"
    for i in range(10):
        deep = deep / f"a_rather_long_folder_name_{i:02d}"
    os.makedirs(deep)
    f = deep / "游戏数据.pak"
    f.write_bytes(COMPRESSIBLE)
    assert len(str(f)) > 300
    assert wof.compress_file(f, Algo.XPRESS8K) is FileOutcome.COMPRESSED
    assert wof.file_algo(f) is Algo.XPRESS8K
    assert wof.decompress_file(f)


def test_filesystem_of_system_drive_is_ntfs() -> None:
    assert wof.filesystem(Path(os.environ["SYSTEMDRIVE"] + "\\")) == "NTFS"


def test_non_ntfs_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    f = _make(tmp_path / "usb.bin")
    before = _sha(f)
    monkeypatch.setattr(wof, "filesystem", lambda p: "exFAT")
    assert not wof.supported(f)
    assert wof.compress_file(f, Algo.XPRESS16K) is FileOutcome.NOT_SUPPORTED
    assert _sha(f) == before


def test_missing_file_is_error(tmp_path: Path) -> None:
    assert wof.compress_file(tmp_path / "nope.bin", Algo.XPRESS16K) is FileOutcome.ERROR
