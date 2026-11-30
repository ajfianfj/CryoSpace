"""Shared data model for scanning: items, categories, and the scan context."""

from __future__ import annotations

import contextlib
import os
import re
import subprocess
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class Text:
    """A sentence in Simplified Chinese and English."""

    zh: str
    en: str

    def for_lang(self, lang: str) -> str:
        return self.zh if lang.lower().startswith("zh") else self.en


class Category(Enum):
    SAFE_DELETE = "safe_delete"
    SHADER_CACHE = "shader_cache"
    SYSTEM = "system"
    GAME_CONTENT = "game_content"
    UNINSTALL = "uninstall"
    COMPRESSION = "compression"


class Status(Enum):
    MEASURED = "measured"
    PARTIAL = "partial"
    ESTIMATED = "estimated"
    NEEDS_ADMIN = "needs_admin"
    NOT_MEASURED = "not_measured"


@dataclass(frozen=True)
class ScanItem:
    id: str
    category: Category
    title: Text
    explanation: Text
    bytes: int | None
    status: Status
    default_checked: bool
    permanent: bool
    frees_drive: str
    caveat: Text | None = None
    # Absolute folders this item measured; cleaning only ever touches these.
    paths: tuple[str, ...] = ()
    min_age_hours: int = 0

    def frees_other_drive(self, selected: str) -> bool:
        return self.frees_drive.upper() != selected.upper()


@dataclass(frozen=True)
class CommandResult:
    exit_code: int
    stdout: str
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and not self.timed_out


class CommandRunner(Protocol):
    def run(self, exe: str, args: Sequence[str], timeout: float) -> CommandResult: ...


class ProcessCommandRunner:
    """Runs a real process without a console window; kills it on timeout."""

    def run(self, exe: str, args: Sequence[str], timeout: float) -> CommandResult:
        try:
            proc = subprocess.Popen(
                [exe, *args],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                stdin=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError:
            return CommandResult(-1, "")
        try:
            out, _ = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_tree(proc)
            # A grandchild (e.g. DismHost.exe) may still hold the pipes: don't wait forever.
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.communicate(timeout=5)
            return CommandResult(-1, "", timed_out=True)
        return CommandResult(proc.returncode, _decode(out))


def _kill_tree(proc: subprocess.Popen[bytes]) -> None:
    """Kill the process and everything it started."""
    import os

    taskkill = os.path.join(os.environ.get("SYSTEMROOT", r"C:\Windows"), "System32", "taskkill.exe")
    with contextlib.suppress(OSError, subprocess.TimeoutExpired):
        subprocess.run(
            [taskkill, "/T", "/F", "/PID", str(proc.pid)],
            capture_output=True,
            timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=False,
        )
    with contextlib.suppress(OSError):
        proc.kill()


def _decode(raw: bytes) -> str:
    """Console tools print in UTF-8 or the OEM code page depending on the tool."""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("mbcs", errors="replace")


ENV_KEYS = (
    "TEMP",
    "LOCALAPPDATA",
    "APPDATA",
    "PROGRAMDATA",
    "WINDIR",
    "SYSTEMDRIVE",
    "PROGRAMFILES",
    "PROGRAMFILES(X86)",
)

_ENV_REF = re.compile(r"%([^%]+)%")


@dataclass(frozen=True)
class ScanContext:
    drive: str
    env: Mapping[str, str]
    is_elevated: bool
    runner: CommandRunner
    now: datetime = field(default_factory=lambda: datetime.now(UTC))
    steam_root: Path | None = None
    total_ram: int = 0

    @property
    def system_drive(self) -> str:
        return self.env.get("SYSTEMDRIVE", "C:")[:1].upper()

    def expand(self, path: str) -> Path | None:
        """Replace ``%VAR%`` from ``env`` (case-insensitive). ``None`` if a variable is unset."""
        lookup = {k.upper(): v for k, v in self.env.items()}
        missing = False

        def sub(m: re.Match[str]) -> str:
            nonlocal missing
            value = lookup.get(m.group(1).upper())
            if value is None:
                missing = True
                return ""
            return value

        expanded = _ENV_REF.sub(sub, path)
        return None if missing else Path(expanded)

    @staticmethod
    def for_current_machine(drive: str) -> ScanContext:
        from cryospace import steam, win32

        env = {k: v for k in ENV_KEYS if (v := os.environ.get(k))}
        return ScanContext(
            drive=drive[:1].upper(),
            env=env,
            is_elevated=win32.is_admin(),
            runner=ProcessCommandRunner(),
            steam_root=steam.find_steam_root(),
            total_ram=win32.total_ram(),
        )


class ScanSource(Protocol):
    """Anything that can look at the machine and report reclaimable items."""

    def scan(self, ctx: ScanContext) -> Iterable[ScanItem]: ...
