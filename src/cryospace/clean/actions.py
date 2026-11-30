"""How each checklist item is actually freed.

File items delete old files under the folders the scan measured. System items only call
official Windows tools (spec §7): powercfg, compact, DISM, CIM via PowerShell, cleanmgr and
the Delivery Optimization cmdlet.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum
from pathlib import Path
from typing import Protocol

from cryospace import steam, vdf
from cryospace.clean.files import delete_old_files
from cryospace.clean.plan import PlanItem
from cryospace.model import CommandRunner, Text


class Outcome(Enum):
    DONE = "done"
    PARTIAL = "partial"
    SKIPPED = "skipped"
    SKIPPED_NO_ADMIN = "skipped_no_admin"
    FAILED = "failed"
    NOT_AVAILABLE = "not_available"


@dataclass(frozen=True)
class ActionResult:
    item_id: str
    outcome: Outcome
    freed_bytes: int | None
    message: Text | None = None
    undo: list[str] | None = None


class Registry(Protocol):
    def set_dword(self, key: str, name: str, value: int) -> None: ...
    def delete_value(self, key: str, name: str) -> None: ...


class WinRegistry:
    """HKEY_LOCAL_MACHINE writer (needs admin)."""

    def set_dword(self, key: str, name: str, value: int) -> None:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, name, 0, winreg.REG_DWORD, value)

    def delete_value(self, key: str, name: str) -> None:
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key, 0, winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, name)
        except FileNotFoundError:
            pass


@dataclass
class ExecEnv:
    runner: CommandRunner
    is_elevated: bool
    now: datetime
    steam_root: Path | None
    system_drive: str
    free_bytes: Callable[[str], int]
    steam_running: Callable[[], bool]
    registry: Registry
    profile: Path | None

    def steam_libraries(self) -> list[Path]:
        return steam.load_library_paths(self.steam_root) if self.steam_root else []


class Action(Protocol):
    needs_admin: bool

    def run(self, item: PlanItem, env: ExecEnv) -> ActionResult: ...


NO_ADMIN = Text("需要管理员授权", "needs administrator permission")


def _no_admin(item: PlanItem) -> ActionResult:
    return ActionResult(item.id, Outcome.SKIPPED_NO_ADMIN, None, NO_ADMIN)


class FileCleanAction:
    def __init__(self, needs_admin: bool = False) -> None:
        self.needs_admin = needs_admin

    def run(self, item: PlanItem, env: ExecEnv) -> ActionResult:
        if self.needs_admin and not env.is_elevated:
            return _no_admin(item)
        cutoff = None
        if item.min_age_hours:
            cutoff = (env.now - timedelta(hours=item.min_age_hours)).timestamp()
        libraries = env.steam_libraries()
        freed = skipped = 0
        refused: list[str] = []
        for raw in item.paths:
            r = delete_old_files(Path(raw), cutoff, libraries, env.profile)
            if r.refused and r.refused != "missing":
                refused.append(f"{raw}: {r.refused}")
            freed += r.freed_bytes
            skipped += r.skipped_files
        if refused and freed == 0:
            reason = "; ".join(refused)
            return ActionResult(
                item.id, Outcome.FAILED, 0, Text(f"拒绝清理：{reason}", f"refused: {reason}")
            )
        if skipped or refused:
            return ActionResult(
                item.id,
                Outcome.PARTIAL,
                freed,
                Text(
                    f"{skipped} 个文件正在使用或受保护，已跳过",
                    f"{skipped} files in use or protected were skipped",
                ),
            )
        return ActionResult(item.id, Outcome.DONE, freed)


STEAM_RUNNING = Text("Steam 正在运行，请先退出 Steam", "Steam is running; quit Steam first")
STEAM_DOWNLOADING = Text("有下载进行中或已暂停", "a download is in progress or paused")
FULLY_INSTALLED = "4"


class SteamFileCleanAction(FileCleanAction):
    """Steam leftovers: only with Steam closed and no download in progress or paused."""

    def run(self, item: PlanItem, env: ExecEnv) -> ActionResult:
        if env.steam_running():
            return ActionResult(item.id, Outcome.SKIPPED, None, STEAM_RUNNING)
        for raw in item.paths:
            steamapps = Path(raw).parent  # <library>\steamapps\downloading → steamapps
            for manifest in steamapps.glob("appmanifest_*.acf"):
                try:
                    data = vdf.parse(manifest.read_text(encoding="utf-8", errors="replace"))
                except (OSError, vdf.VdfError):
                    continue
                flags = vdf.get_str(data, "AppState", "StateFlags")
                if flags is not None and flags != FULLY_INSTALLED:
                    return ActionResult(item.id, Outcome.SKIPPED, None, STEAM_DOWNLOADING)
        return super().run(item, env)


def _first_line(text: str) -> str:
    return next((line.strip() for line in text.splitlines() if line.strip()), "")


class CommandAction:
    needs_admin = True

    def __init__(
        self,
        argv: Callable[[ExecEnv], Sequence[str]],
        timeout: float = 600,
        undo: Sequence[str] | None = None,
    ) -> None:
        self.argv = argv
        self.timeout = timeout
        self.undo = list(undo) if undo else None

    def run(self, item: PlanItem, env: ExecEnv) -> ActionResult:
        if not env.is_elevated:
            return _no_admin(item)
        before = env.free_bytes(env.system_drive)
        exe, *args = self.argv(env)
        result = env.runner.run(exe, args, self.timeout)
        after = env.free_bytes(env.system_drive)
        if result.timed_out:
            return ActionResult(item.id, Outcome.FAILED, None, Text("超时", "timed out"))
        if not result.ok:
            line = _first_line(result.stdout) or f"exit code {result.exit_code}"
            return ActionResult(item.id, Outcome.FAILED, None, Text(line, line))
        return ActionResult(item.id, Outcome.DONE, max(0, after - before), undo=self.undo)


def _powershell(script: str) -> list[str]:
    return ["powershell", "-NoProfile", "-NonInteractive", "-Command", script]


def restore_points_script(system_drive: str) -> str:
    """Delete every restore point on the system drive except the newest one."""
    letter = system_drive[:1].upper()
    return (
        f"$v = (Get-CimInstance Win32_Volume -Filter \"DriveLetter='{letter}:'\").DeviceID; "
        "Get-CimInstance Win32_ShadowCopy | Where-Object VolumeName -eq $v | "
        "Sort-Object InstallDate | Select-Object -SkipLast 1 | Remove-CimInstance"
    )


VOLUME_CACHES = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\VolumeCaches"
PREVIOUS_INSTALLS_KEY = VOLUME_CACHES + r"\Previous Installations"
SAGE_ID = 42
STATE_FLAGS = f"StateFlags{SAGE_ID:04d}"


class WindowsOldAction:
    """Removes Windows.old through Windows' own Disk Cleanup (cleanmgr)."""

    needs_admin = True

    def system_root(self, env: ExecEnv) -> Path:
        return Path(f"{env.system_drive}:\\")

    def run(self, item: PlanItem, env: ExecEnv) -> ActionResult:
        if not env.is_elevated:
            return _no_admin(item)
        before = env.free_bytes(env.system_drive)
        try:
            env.registry.set_dword(PREVIOUS_INSTALLS_KEY, STATE_FLAGS, 2)
            result = env.runner.run("cleanmgr", [f"/sagerun:{SAGE_ID}"], 3600)
        finally:
            env.registry.delete_value(PREVIOUS_INSTALLS_KEY, STATE_FLAGS)
        after = env.free_bytes(env.system_drive)
        if result.timed_out:
            return ActionResult(item.id, Outcome.FAILED, None, Text("超时", "timed out"))
        if (self.system_root(env) / "Windows.old").exists():
            return ActionResult(
                item.id,
                Outcome.FAILED,
                max(0, after - before),
                Text("磁盘清理没有删掉 Windows.old", "Disk Cleanup did not remove Windows.old"),
            )
        return ActionResult(item.id, Outcome.DONE, max(0, after - before))


def _fixed(*argv: str) -> Callable[[ExecEnv], Sequence[str]]:
    return lambda env: argv


_ACTIONS: dict[str, Action] = {
    "user-temp": FileCleanAction(),
    "crash-dumps": FileCleanAction(),
    "pip-cache": FileCleanAction(),
    "npm-cache": FileCleanAction(),
    "installer-leftovers": FileCleanAction(),
    "shader-nvidia": FileCleanAction(),
    "shader-amd": FileCleanAction(),
    "shader-d3d": FileCleanAction(),
    "windows-temp": FileCleanAction(needs_admin=True),
    "wu-download": FileCleanAction(needs_admin=True),
    "delivery-opt": CommandAction(
        lambda env: _powershell("Delete-DeliveryOptimizationCache -Force")
    ),
    "hiberfil-reduced": CommandAction(
        _fixed("powercfg", "/h", "/type", "reduced"), undo=["powercfg", "/h", "/type", "full"]
    ),
    "compact-os": CommandAction(
        _fixed("compact", "/compactos:always"),
        timeout=3600,
        undo=["compact", "/compactos:never"],
    ),
    "winsxs-cleanup": CommandAction(
        _fixed("dism", "/Online", "/Cleanup-Image", "/StartComponentCleanup", "/ResetBase"),
        timeout=3600,
    ),
    "restore-points": CommandAction(
        lambda env: _powershell(restore_points_script(env.system_drive))
    ),
}

# Ids that get a per-library suffix such as "-e" or "-e2".
_PREFIXED: dict[str, Callable[[], Action]] = {
    "steam-downloading-": SteamFileCleanAction,
    "shader-steam-": SteamFileCleanAction,
}


def action_for(item_id: str) -> Action | None:
    """The action for a checklist item, or ``None`` if it can't be done in this version."""
    if item_id == "windows-old":
        return WindowsOldAction()
    if item_id in _ACTIONS:
        return _ACTIONS[item_id]
    for prefix, make in _PREFIXED.items():
        if item_id.startswith(prefix):
            return make()
    return None


def steam_is_running() -> bool:
    if sys.platform != "win32":
        return False
    from cryospace.model import ProcessCommandRunner

    out = (
        ProcessCommandRunner().run("tasklist", ["/FI", "IMAGENAME eq steam.exe", "/NH"], 15).stdout
    )
    return "steam.exe" in out.lower()
