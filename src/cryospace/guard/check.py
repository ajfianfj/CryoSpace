"""The daily space check (spec §6B), run by a user-level scheduled task.

When free space on the system drive drops below the safety line (rebound margin + 5 GB):
  1. re-compress programs in user-writable folders that grew after an update,
  2. compress the least-recently-used programs there, until back above the line,
  3. if still short, show a notification (programs in Program Files need administrator
     rights: the user opens CryoSpace and approves once).
It never deletes anything, and switches the hourly check on while space is low.
"""

from __future__ import annotations

import contextlib
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from cryospace.compress.software import soft_key
from cryospace.compress.state import State
from cryospace.settings import Settings

SAFETY_SLACK = 5_000_000_000

NOTE = "空间快满了，打开 CryoSpace 处理 / Disk almost full — open CryoSpace to free space"


@dataclass
class GuardEnv:
    free: Callable[[], int]  # free bytes on the system drive, measured now
    state: State
    settings: Settings
    user_programs: Callable[[], list[Path]]  # program folders the user can write to
    admin_programs: Callable[[], list[Path]]  # program folders that need admin
    compress: Callable[[Path], int]  # compress one program folder, returns bytes saved
    set_hourly: Callable[[bool], None]
    notify: Callable[[str], None]
    ensure_emergency: Callable[[int], bool]
    current_size: Callable[[str], int]
    drive: str = field(default_factory=lambda: os.environ.get("SYSTEMDRIVE", "C:")[:1])


@dataclass
class GuardReport:
    free_before: int
    free_after: int
    safety_line: int
    low: bool
    compressed: list[str] = field(default_factory=list)
    notified: bool = False


def safety_line(state: State, settings: Settings, drive: str = "C") -> int:
    """Rebound margin of what's compressed on ``drive`` (the drive being checked) + 5 GB."""
    margin = state.margin_on(drive) if settings.rebound_margin else 0
    return margin + SAFETY_SLACK


def last_used(folder: Path) -> float:
    """When the program was last used: newest access time of its .exe files (falls back to
    modification time where Windows doesn't keep access times)."""
    newest = 0.0
    for dirpath, dirnames, filenames in os.walk(folder):
        dirnames[:] = []  # executables live at the top of a program folder
        for name in filenames:
            if name.lower().endswith(".exe"):
                try:
                    st = os.stat(os.path.join(dirpath, name))
                except OSError:
                    continue
                newest = max(newest, st.st_atime, st.st_mtime)
    if newest == 0.0:
        with contextlib.suppress(OSError):
            newest = folder.stat().st_mtime
    return newest


def run_guard(env: GuardEnv) -> GuardReport:
    line = safety_line(env.state, env.settings, env.drive)
    before = env.free()
    env.ensure_emergency(before)
    report = GuardReport(before, before, line, low=before < line)
    if not report.low:
        env.set_hourly(False)
        return report
    env.set_hourly(True)

    programs = env.user_programs()
    keys = {soft_key(p): p for p in programs}
    grown = [keys[e.key] for e in env.state.grown(env.current_size) if e.key in keys]
    fresh = [p for p in programs if soft_key(p) not in env.state.entries]
    fresh.sort(key=last_used)  # least recently used first
    for folder in [*grown, *fresh]:
        if env.free() >= line:
            break
        if env.settings.mode_for(soft_key(folder)) == "never":
            continue
        env.compress(folder)
        report.compressed.append(str(folder))
    report.free_after = env.free()
    if report.free_after < line:
        env.notify(NOTE)
        report.notified = True
    return report


TOAST_SCRIPT = (
    "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, "
    "ContentType = WindowsRuntime] > $null; "
    "$t = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent("
    "[Windows.UI.Notifications.ToastTemplateType]::ToastText02); "
    "$x = $t.GetElementsByTagName('text'); "
    "$x.Item(0).AppendChild($t.CreateTextNode('CryoSpace')) > $null; "
    "$x.Item(1).AppendChild($t.CreateTextNode($env:CRYOSPACE_NOTE)) > $null; "
    "$id = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe'; "
    "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($id).Show("
    "[Windows.UI.Notifications.ToastNotification]::new($t))"
)


def toast(message: str) -> None:
    """Windows notification through PowerShell (the text is passed via the environment,
    never pasted into the script)."""
    import subprocess

    from cryospace.clean.actions import powershell

    env = {**os.environ, "CRYOSPACE_NOTE": message}
    subprocess.run(
        [powershell(), "-NoProfile", "-NonInteractive", "-Command", TOAST_SCRIPT],
        env=env,
        capture_output=True,
        timeout=30,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
