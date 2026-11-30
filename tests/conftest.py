from __future__ import annotations

import os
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
