import os
import subprocess
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from cryospace import win32
from cryospace.model import Text
from cryospace.sizer import measure


def _file(
    path: Path, size: int, age: timedelta = timedelta(0), created_age: timedelta | None = None
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    now = datetime.now(UTC)
    t = (now - age).timestamp()
    os.utime(path, (t, t))
    created = (now - (age if created_age is None else created_age)).timestamp()
    win32.set_times(path, created=created, modified=t)
    return path


def test_sums_nested_files_rounded_to_cluster(tmp_path: Path) -> None:
    for p in ("a.bin", "d1/b.bin", "d1/d2/c.bin"):
        _file(tmp_path / p, 1000)
    cluster = win32.cluster_size(tmp_path)
    result = measure(tmp_path)
    assert result.bytes == 3 * cluster
    assert not result.partial
    assert not result.access_denied


def test_does_not_follow_junctions(tmp_path: Path) -> None:
    _file(tmp_path / "big.bin", 10_000_000)
    link = tmp_path / "loop"
    subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(tmp_path)], check=True, capture_output=True
    )
    result = measure(tmp_path)
    assert 10_000_000 <= result.bytes < 10_100_000


def test_min_age_excludes_recent_files(tmp_path: Path) -> None:
    _file(tmp_path / "old.bin", 5000, age=timedelta(days=2))
    _file(tmp_path / "new.bin", 5000)
    cluster = win32.cluster_size(tmp_path)
    expected = -(-5000 // cluster) * cluster
    assert measure(tmp_path, min_age=timedelta(hours=24)).bytes == expected


@pytest.fixture
def denied_dir(tmp_path: Path) -> Iterator[Path]:
    locked = tmp_path / "locked"
    _file(locked / "secret.bin", 4096)
    user = os.environ["USERNAME"]
    subprocess.run(
        ["icacls", str(locked), "/deny", f"{user}:(OI)(CI)(RD)"], check=True, capture_output=True
    )
    yield locked
    subprocess.run(["icacls", str(locked), "/remove:d", user], check=True, capture_output=True)


def test_access_denied_reports_partial(tmp_path: Path, denied_dir: Path) -> None:
    _file(tmp_path / "visible.bin", 4096)
    result = measure(tmp_path)
    assert result.partial
    assert not result.access_denied
    assert result.bytes >= 4096


def test_access_denied_root(denied_dir: Path) -> None:
    result = measure(denied_dir)
    assert result.access_denied
    assert result.bytes == 0


def test_missing_root_is_zero(tmp_path: Path) -> None:
    result = measure(tmp_path / "nope")
    assert (result.bytes, result.partial, result.access_denied) == (0, False, False)


def test_non_ascii_path(tmp_path: Path) -> None:
    _file(tmp_path / "项目" / "文件.bin", 100)
    assert measure(tmp_path).bytes > 0


def test_text_picks_language() -> None:
    t = Text("缓存", "Cache")
    assert t.for_lang("zh-CN") == "缓存"
    assert t.for_lang("en") == "Cache"


def test_hardlinks_counted_once_when_deduping(tmp_path: Path) -> None:
    original = _file(tmp_path / "a" / "file.bin", 1_000_000)
    (tmp_path / "b").mkdir()
    os.link(original, tmp_path / "b" / "link.bin")
    single = measure(tmp_path / "a").bytes
    assert measure(tmp_path, dedupe_hardlinks=True).bytes == single


def test_junction_root_is_not_followed(tmp_path: Path) -> None:
    target = tmp_path / "elsewhere"
    _file(target / "big.bin", 1_000_000)
    link = tmp_path / "link"
    subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True
    )
    assert measure(link).bytes == 0


def test_paths_longer_than_260_chars_are_counted(tmp_path: Path) -> None:
    deep = Path(win32.long_path(tmp_path))
    for i in range(12):
        deep = deep / f"folder_with_a_long_name_{i:02d}"
    os.makedirs(deep)
    (deep / "f.bin").write_bytes(b"x" * 5000)
    assert len(str(deep)) > 300
    result = measure(tmp_path)
    assert result.bytes >= 5000
    assert not result.partial


def test_min_age_uses_creation_time_too(tmp_path: Path) -> None:
    # Installers unpack archives keeping old modification times; creation time is now.
    _file(tmp_path / "unpacked.bin", 5000, age=timedelta(days=3), created_age=timedelta(0))
    assert measure(tmp_path, min_age=timedelta(hours=24)).bytes == 0


def test_wof_compressed_file_counts_real_size(tmp_path: Path) -> None:
    # WOF-compressed files carry no visible attribute in directory listings.
    f = tmp_path / "big.dll"
    f.write_bytes(b"CryoSpace test data " * 200_000)  # 4 MB
    subprocess.run(["compact", "/c", "/exe:xpress16k", str(f)], check=True, capture_output=True)
    try:
        result = measure(tmp_path)
        assert result.bytes < 1_000_000
        assert result.logical_bytes == 4_000_000
    finally:
        subprocess.run(["compact", "/u", "/exe", str(f)], capture_output=True)
