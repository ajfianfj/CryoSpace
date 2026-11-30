"""The user-level scheduled tasks that run the daily (and, when space is low, hourly) check.

Always created through the real ``schtasks.exe`` and never with ``/RL HIGHEST``: the check
runs with the user's normal rights (spec §6B: no elevated resident component in v1).
"""

from __future__ import annotations

import subprocess
import sys

from cryospace import win32
from cryospace.model import CommandRunner, ProcessCommandRunner

DAILY = r"\CryoSpace\Daily"
HOURLY = r"\CryoSpace\Hourly"
DAILY_AT = "12:00"


def schtasks() -> str:
    from pathlib import Path

    return str(Path(win32.system_directory()) / "schtasks.exe")


def guard_command() -> str:
    """The command line the task runs."""
    if getattr(sys, "frozen", False):
        # Prefer the windowed CryoSpace.exe next to us: the daily check then never flashes
        # a console window.
        from pathlib import Path

        gui = Path(sys.executable).with_name("CryoSpace.exe")
        exe = str(gui) if gui.is_file() else sys.executable
        return subprocess.list2cmdline([exe, "_guard"])
    return subprocess.list2cmdline([sys.executable, "-m", "cryospace", "_guard"])


def _run(runner: CommandRunner | None, args: list[str]) -> bool:
    return (runner or ProcessCommandRunner()).run(schtasks(), args, 30).ok


def install_daily(command: str, runner: CommandRunner | None = None) -> bool:
    return _run(
        runner, ["/Create", "/SC", "DAILY", "/ST", DAILY_AT, "/TN", DAILY, "/TR", command, "/F"]
    )


def set_hourly(command: str, on: bool, runner: CommandRunner | None = None) -> bool:
    if on:
        return _run(runner, ["/Create", "/SC", "HOURLY", "/TN", HOURLY, "/TR", command, "/F"])
    return _run(runner, ["/Delete", "/TN", HOURLY, "/F"])


def uninstall(runner: CommandRunner | None = None) -> None:
    for name in (DAILY, HOURLY):
        _run(runner, ["/Delete", "/TN", name, "/F"])


def installed(runner: CommandRunner | None = None) -> dict[str, bool]:
    return {name: _run(runner, ["/Query", "/TN", name]) for name in (DAILY, HOURLY)}
