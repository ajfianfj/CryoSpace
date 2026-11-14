import os
import subprocess
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from cryospace import win32
from cryospace.model import Text
from cryospace.sizer import measure


def _file(path: Path, size: int, age: timedelta = timedelta(0)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    t = (datetime.now(UTC) - age).timestamp()
    os.utime(path, (t, t))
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
