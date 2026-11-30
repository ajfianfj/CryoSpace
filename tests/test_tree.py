import contextlib
import ctypes
import hashlib
import os
import stat
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

from cryospace import win32, wof
from cryospace.compress.tree import compress_tree, decompress_tree
from cryospace.wof import Algo

DATA = b"game asset data, quite repetitive, compresses well\n" * 80_000  # ~4 MB


def _hashes(root: Path) -> dict[str, str]:
    out = {}
    for dp, _, fns in os.walk(root):
        for fn in fns:
            p = Path(dp) / fn
            with contextlib.suppress(OSError):
                out[str(p.relative_to(root))] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def _w(path: Path, data: bytes = DATA) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


@pytest.fixture
def game(tmp_path: Path) -> Path:
    root = tmp_path / "Game"
    _w(root / "bin" / "game.exe")
    _w(root / "data" / "level1.pak")
    _w(root / "data" / "level2.pak")
    _w(root / "data" / "music.ogg")  # low-benefit extension
    _w(root / "data" / "noise.bin", os.urandom(500_000))  # not beneficial
    _w(root / "drivers" / "anticheat.sys")  # never compressed
    return root


def test_round_trip_keeps_every_file_identical(game: Path) -> None:
    before = _hashes(game)
    result = compress_tree(game, Algo.XPRESS16K)
    assert result.refused is None
    assert _hashes(game) == before
    assert result.after < result.before
    assert wof.file_algo(game / "data" / "level1.pak") is Algo.XPRESS16K
    undone = decompress_tree(game)
    assert _hashes(game) == before
    assert wof.file_algo(game / "data" / "level1.pak") is None
    assert undone.compressed == 0


def test_counts_and_skips(game: Path) -> None:
    result = compress_tree(game, Algo.XPRESS16K)
    assert result.files == 6
    assert result.compressed == 3
    assert result.skipped_ext == 2  # .ogg and .sys
    assert result.kept == 1  # noise.bin
    assert wof.file_algo(game / "data" / "music.ogg") is None
    assert wof.file_algo(game / "drivers" / "anticheat.sys") is None


def test_already_compressed_same_algo_is_left_alone(game: Path) -> None:
    compress_tree(game, Algo.XPRESS16K)
    again = compress_tree(game, Algo.XPRESS16K)
    assert again.compressed == 0
    assert again.already == 3


def test_recompress_with_other_algo(game: Path) -> None:
    compress_tree(game, Algo.XPRESS8K)
    result = compress_tree(game, Algo.LZX, recompress=True)
    assert result.compressed == 3
    assert wof.file_algo(game / "bin" / "game.exe") is Algo.LZX


def test_junction_not_followed(tmp_path: Path, game: Path) -> None:
    outside = _w(tmp_path / "outside" / "keep.dat")
    subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(game / "link"), str(tmp_path / "outside")],
        check=True,
        capture_output=True,
    )
    compress_tree(game, Algo.XPRESS16K)
    assert wof.file_algo(outside) is None


@pytest.fixture
def busy_and_readonly(game: Path) -> Iterator[tuple[Path, Path]]:
    busy = _w(game / "data" / "busy.pak")
    ro = _w(game / "data" / "ro.pak")
    os.chmod(ro, stat.S_IREAD)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = ctypes.c_void_p
    handle = kernel32.CreateFileW(str(busy), 0x40000000, 1, None, 3, 0x80, None)
    yield busy, ro
    kernel32.CloseHandle(ctypes.c_void_p(handle))
    os.chmod(ro, stat.S_IWRITE)


def test_in_use_and_readonly_skipped(game: Path, busy_and_readonly: tuple[Path, Path]) -> None:
    busy, ro = busy_and_readonly
    attrs = os.stat(ro).st_file_attributes
    result = compress_tree(game, Algo.XPRESS16K)
    assert result.skipped_in_use == 1
    assert result.skipped_readonly == 1
    assert wof.file_algo(busy) is None and wof.file_algo(ro) is None
    assert os.stat(ro).st_file_attributes == attrs


def test_windows_folder_refused() -> None:
    result = compress_tree(Path(win32.windows_directory()) / "Fonts", Algo.XPRESS16K)
    assert result.refused == "windows folder"
    assert result.files == 0


def test_missing_root_refused(tmp_path: Path) -> None:
    assert compress_tree(tmp_path / "nope", Algo.XPRESS16K).refused == "missing"
