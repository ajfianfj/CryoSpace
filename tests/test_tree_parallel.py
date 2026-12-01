"""Compression works on several files at once, with every folder still locked."""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import pytest

from cryospace import wof
from cryospace.compress import tree
from cryospace.compress.tree import compress_tree, decompress_tree
from cryospace.wof import Algo, FileOutcome


def _files(root: Path, dirs: int = 3, per_dir: int = 4) -> list[Path]:
    made = []
    for d in range(dirs):
        for f in range(per_dir):
            path = root / f"d{d}" / f"f{f}.bin"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"a" * 4096)
            made.append(path)
    return made


class Concurrency:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.now = 0
        self.peak = 0

    def enter(self) -> None:
        with self.lock:
            self.now += 1
            self.peak = max(self.peak, self.now)
        time.sleep(0.05)
        with self.lock:
            self.now -= 1


def test_compress_tree_works_on_several_files_at_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    made = _files(tmp_path / "app")
    seen = Concurrency()

    def fake_compress(path: str, algo: Algo) -> FileOutcome:
        seen.enter()
        return FileOutcome.COMPRESSED

    monkeypatch.setattr(wof, "compress_file", fake_compress)
    result = compress_tree(tmp_path / "app", Algo.XPRESS16K)
    assert seen.peak > 1
    assert result.files == result.compressed == len(made)
    assert sorted(result.compressed_paths) == result.compressed_paths  # stable order


def test_decompress_tree_works_on_several_files_at_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    made = _files(tmp_path / "app")
    seen = Concurrency()

    def fake_decompress(path: str) -> bool:
        seen.enter()
        return True

    monkeypatch.setattr(wof, "file_algo", lambda path: Algo.XPRESS16K)
    monkeypatch.setattr(wof, "decompress_file", fake_decompress)
    result = decompress_tree(tmp_path / "app")
    assert seen.peak > 1 and result.files == len(made) and result.errors == 0


def test_every_folder_stays_locked_while_its_files_are_compressed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "app"
    _files(root)
    renamed: list[str] = []

    def fake_compress(path: str, algo: Algo) -> FileOutcome:
        # Try to swap the file's folder and the top folder while the file is worked on.
        for folder in (os.path.dirname(path), str(root)):
            try:
                os.rename(folder, folder + "-moved")
                renamed.append(folder)
            except OSError:
                pass
        return FileOutcome.COMPRESSED

    monkeypatch.setattr(wof, "compress_file", fake_compress)
    compress_tree(root, Algo.XPRESS16K)
    assert renamed == []


def test_worker_count_is_bounded() -> None:
    assert 2 <= tree.WORKERS <= 16
