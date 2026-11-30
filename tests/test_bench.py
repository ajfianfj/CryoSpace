from pathlib import Path

import pytest

from cryospace import wof
from cryospace.compress import bench
from cryospace.compress.bench import (
    BenchResult,
    NotEnoughSpace,
    choose_game_algo,
    choose_software_algo,
)
from cryospace.wof import Algo

MB = 1 << 20


def _tree(root: Path) -> Path:
    for i in range(30):
        f = root / f"d{i % 3}" / f"file{i}.dat"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes((b"x%d " % i) * (20_000 * (i + 1)))
    (root / "movie.mp4").write_bytes(b"m" * 2 * MB)  # never sampled (not compressed either)
    (root / "tiny.txt").write_bytes(b"t" * 100)  # too small to sample
    return root


def test_sampling_is_deterministic_and_capped(tmp_path: Path) -> None:
    root = _tree(tmp_path / "game")
    a = bench.sample_files(root, cap=5 * MB, slice_bytes=1 * MB, seed=7)
    b = bench.sample_files(root, cap=5 * MB, slice_bytes=1 * MB, seed=7)
    assert a == b
    assert sum(s.length for s in a) <= 5 * MB + 1 * MB
    assert all(s.length <= 1 * MB for s in a)
    assert all(s.path.suffix not in (".mp4", ".txt") for s in a)
    assert all(s.offset % 4096 == 0 for s in a)


R = BenchResult


def test_choose_game_algo_picks_most_saving_within_cap() -> None:
    results = {
        Algo.XPRESS8K: R(saving=0.40, slowdown=-0.10, seconds=1.0),
        Algo.XPRESS16K: R(saving=0.44, slowdown=0.03, seconds=1.0),
        Algo.LZX: R(saving=0.52, slowdown=0.08, seconds=1.0),
    }
    assert choose_game_algo(results, cap=0.05) is Algo.XPRESS16K
    assert choose_game_algo(results, cap=0.10) is Algo.LZX


def test_choose_game_algo_skips_low_saving_or_all_too_slow() -> None:
    low = {Algo.XPRESS16K: R(0.02, 0.0, 1.0), Algo.LZX: R(0.025, 0.0, 1.0)}
    assert choose_game_algo(low, cap=0.10) is None
    slow = {Algo.XPRESS16K: R(0.40, 0.20, 1.0), Algo.LZX: R(0.50, 0.40, 1.0)}
    assert choose_game_algo(slow, cap=0.05) is None


def test_choose_software_algo() -> None:
    gb = 1_000_000_000
    results = {Algo.XPRESS16K: R(0.55, -0.15, 2.0), Algo.LZX: R(0.64, 0.30, 2.9)}
    # sample of 1 GB: LZX costs 0.9 s more per GB
    assert (
        choose_software_algo("faster", results, program_bytes=5 * gb, sample_bytes=gb)
        is Algo.XPRESS16K
    )
    assert (
        choose_software_algo("smaller", results, program_bytes=1 * gb, sample_bytes=gb) is Algo.LZX
    )
    assert (
        choose_software_algo("smaller", results, program_bytes=2 * gb, sample_bytes=gb)
        is Algo.XPRESS16K
    )
    assert choose_software_algo("smaller", None, program_bytes=gb, sample_bytes=0) is Algo.XPRESS16K


def test_sandbox_removed_on_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _tree(tmp_path / "game")

    def boom(path: object, algo: object) -> object:
        raise RuntimeError("interrupted")

    monkeypatch.setattr(wof, "compress_file", boom)
    with pytest.raises(RuntimeError):
        bench.bench(root, [Algo.XPRESS16K], tmp_path / "work", cap=2 * MB, slice_bytes=MB)
    assert not any((tmp_path / "work").glob(".cryospace-bench-*"))


def test_not_enough_space_for_samples(tmp_path: Path) -> None:
    root = _tree(tmp_path / "game")
    with pytest.raises(NotEnoughSpace):
        bench.bench(
            root,
            [Algo.XPRESS16K],
            tmp_path / "work",
            cap=2 * MB,
            slice_bytes=MB,
            free_bytes=lambda p: 10 * MB,
        )
    assert not any((tmp_path / "work").glob(".cryospace-bench-*"))


def test_bench_measures_real_saving(tmp_path: Path) -> None:
    root = _tree(tmp_path / "game")
    report = bench.bench(
        root, [Algo.XPRESS16K, Algo.LZX], tmp_path / "work", cap=8 * MB, slice_bytes=MB, repeats=1
    )
    assert report.sample_bytes > 0
    assert set(report.results) == {Algo.XPRESS16K, Algo.LZX}
    assert 0.5 < report.results[Algo.LZX].saving <= 1.0
    assert not any((tmp_path / "work").glob(".cryospace-bench-*"))
    for f in root.rglob("*.dat"):  # originals untouched
        assert wof.file_algo(f) is None


@pytest.mark.slow
def test_cold_read_reads_every_byte_unbuffered(tmp_path: Path) -> None:
    f = tmp_path / "big.bin"
    f.write_bytes(b"\x01" * (64 * MB + 12345))  # not sector-aligned length on purpose
    seconds, read = bench.cold_read([f], threads=2)
    assert read == f.stat().st_size
    assert seconds > 0
