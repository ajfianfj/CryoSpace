"""How each checklist item is actually freed.

File items delete old files under the folders the scan measured. System items only call
official Windows tools (spec §7): powercfg, compact, DISM, the System Restore API, cleanmgr
and the Delivery Optimization cmdlet.

Security notes (phase-2 review):
* Tools are started by absolute path from the real System32 folder, never by bare name,
  so a planted ``dism.exe`` next to CryoSpace.exe can't run elevated.
* Admin-only file items ignore the paths and ages in the plan and use their own fixed
  folders, so a tampered plan can't point an elevated delete somewhere else.
* Undo commands are built in here; nothing read from disk is ever executed.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from cryospace import steam, vdf, win32
from cryospace.clean.files import delete_old_files
from cryospace.clean.plan import PlanItem
from cryospace.model import CommandRunner, ScanContext, Text

if TYPE_CHECKING:
    from cryospace.compress.scope import DriveScope
    from cryospace.transfer.mover import MoveResult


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


def system32(*parts: str) -> str:
    """Absolute path inside the real System32 folder (from the Windows API, not %PATH%)."""
    return str(Path(win32.system_directory(), *parts))


def powercfg() -> str:
    return system32("powercfg.exe")


def compact() -> str:
    return system32("compact.exe")


def dism() -> str:
    return system32("dism.exe")


def cleanmgr() -> str:
    return system32("cleanmgr.exe")


def powershell() -> str:
    return system32("WindowsPowerShell", "v1.0", "powershell.exe")


def tasklist() -> str:
    return system32("tasklist.exe")


# The only undo commands that exist. History entries just name the item.
_UNDO: dict[str, Callable[[], list[str]]] = {
    "hiberfil-reduced": lambda: [powercfg(), "/h", "/type", "full"],
    "compact-os": lambda: [compact(), "/compactos:never"],
}


def undo_command(item_id: str) -> list[str] | None:
    make = _UNDO.get(item_id)
    return make() if make else None


class Registry(Protocol):
    def set_dword(self, key: str, name: str, value: int) -> None: ...
    def delete_value(self, key: str, name: str) -> None: ...
    def subkeys(self, key: str) -> list[str]: ...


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

    def subkeys(self, key: str) -> list[str]:
        import winreg

        names: list[str] = []
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as k:
                i = 0
                while True:
                    try:
                        names.append(winreg.EnumKey(k, i))
                    except OSError:
                        return names
                    i += 1
        except FileNotFoundError:
            return names


def _open_url(url: str) -> None:
    import os

    os.startfile(url)  # Windows only


def _wait_enter(prompt: Text) -> None:
    input(prompt.zh + " / " + prompt.en)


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
    remove_restore_point: Callable[[int], bool] = field(default=win32.remove_restore_point)
    open_url: Callable[[str], None] = field(default=_open_url)
    wait_user: Callable[[Text], None] = field(default=_wait_enter)
    sleep: Callable[[float], None] = field(default=time.sleep)

    def steam_libraries(self) -> list[Path]:
        return steam.load_library_paths(self.steam_root) if self.steam_root else []


class Action(Protocol):
    needs_admin: bool

    def run(self, item: PlanItem, env: ExecEnv) -> ActionResult: ...


NO_ADMIN = Text("需要管理员授权", "needs administrator permission")


def _no_admin(item: PlanItem) -> ActionResult:
    return ActionResult(item.id, Outcome.SKIPPED_NO_ADMIN, None, NO_ADMIN)


class FileCleanAction:
    """Delete old files under the item's folders.

    ``fixed`` (admin items): ``(folders, min_age_hours)`` decided here, not by the plan.
    """

    def __init__(
        self,
        needs_admin: bool = False,
        fixed: Callable[[], tuple[list[Path], int]] | None = None,
    ) -> None:
        self.needs_admin = needs_admin
        self.fixed = fixed

    def run(self, item: PlanItem, env: ExecEnv) -> ActionResult:
        if self.needs_admin and not env.is_elevated:
            return _no_admin(item)
        if self.fixed is not None:
            paths, min_age_hours = self.fixed()
        else:
            paths, min_age_hours = [Path(p) for p in item.paths], item.min_age_hours
        cutoff = None
        if min_age_hours:
            cutoff = (env.now - timedelta(hours=min_age_hours)).timestamp()
        libraries = env.steam_libraries()
        freed = skipped = skipped_dirs = 0
        refused: list[str] = []
        for path in paths:
            r = delete_old_files(path, cutoff, libraries, env.profile)
            if r.refused and r.refused != "missing":
                refused.append(f"{path}: {r.refused}")
            freed += r.freed_bytes
            skipped += r.skipped_files
            skipped_dirs += r.skipped_dirs
        if refused and freed == 0:
            reason = "; ".join(refused)
            return ActionResult(
                item.id, Outcome.FAILED, 0, Text(f"拒绝清理：{reason}", f"refused: {reason}")
            )
        if skipped or skipped_dirs or refused:
            return ActionResult(
                item.id,
                Outcome.PARTIAL,
                freed,
                Text(
                    f"{skipped} 个文件、{skipped_dirs} 个文件夹正在使用或受保护，已跳过",
                    f"{skipped} files and {skipped_dirs} folders in use or protected were skipped",
                ),
            )
        return ActionResult(item.id, Outcome.DONE, freed)


def _windows_folder(*parts: str) -> Callable[[], list[Path]]:
    return lambda: [Path(win32.windows_directory(), *parts)]


STEAM_RUNNING = Text("Steam 正在运行，请先退出 Steam", "Steam is running; quit Steam first")
STEAM_DOWNLOADING = Text("有下载进行中或已暂停", "a download is in progress or paused")
STEAM_UNKNOWN = Text(
    "无法确认 Steam 的下载状态，为安全起见跳过", "could not check Steam downloads; skipped"
)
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
                    return ActionResult(item.id, Outcome.SKIPPED, None, STEAM_UNKNOWN)
                flags = vdf.get_str(data, "AppState", "StateFlags")
                if flags is None:
                    return ActionResult(item.id, Outcome.SKIPPED, None, STEAM_UNKNOWN)
                if flags != FULLY_INSTALLED:
                    return ActionResult(item.id, Outcome.SKIPPED, None, STEAM_DOWNLOADING)
        return super().run(item, env)


def _first_line(text: str) -> str:
    return next((line.strip() for line in text.splitlines() if line.strip()), "")


def _failed(item: PlanItem, result_stdout: str, exit_code: int, timed_out: bool) -> ActionResult:
    if timed_out:
        return ActionResult(item.id, Outcome.FAILED, None, Text("超时", "timed out"))
    line = _first_line(result_stdout) or f"exit code {exit_code}"
    return ActionResult(item.id, Outcome.FAILED, None, Text(line, line))


class CommandAction:
    needs_admin = True

    def __init__(self, argv: Callable[[ExecEnv], Sequence[str]], timeout: float = 600) -> None:
        self.argv = argv
        self.timeout = timeout

    def run(self, item: PlanItem, env: ExecEnv) -> ActionResult:
        if not env.is_elevated:
            return _no_admin(item)
        before = env.free_bytes(env.system_drive)
        exe, *args = self.argv(env)
        result = env.runner.run(exe, args, self.timeout)
        after = env.free_bytes(env.system_drive)
        if not result.ok:
            return _failed(item, result.stdout, result.exit_code, result.timed_out)
        return ActionResult(
            item.id, Outcome.DONE, max(0, after - before), undo=undo_command(item.id)
        )


def _powershell(script: str) -> list[str]:
    return [powershell(), "-NoProfile", "-NonInteractive", "-Command", script]


LIST_RESTORE_POINTS = (
    "Get-CimInstance -Namespace root/default -ClassName SystemRestore | "
    "ForEach-Object { $_.SequenceNumber }"
)


class RestorePointsAction:
    """Delete System Restore points, keeping the newest one.

    Uses the System Restore API (SRRemoveRestorePoint) so only restore points are removed,
    never shadow copies made by backup software.
    """

    needs_admin = True

    def run(self, item: PlanItem, env: ExecEnv) -> ActionResult:
        if not env.is_elevated:
            return _no_admin(item)
        before = env.free_bytes(env.system_drive)
        exe, *args = _powershell(LIST_RESTORE_POINTS)
        result = env.runner.run(exe, args, 120)
        if not result.ok:
            return _failed(item, result.stdout, result.exit_code, result.timed_out)
        numbers = sorted(int(n) for n in result.stdout.split() if n.strip().isdigit())
        failures = [n for n in numbers[:-1] if not env.remove_restore_point(n)]
        after = env.free_bytes(env.system_drive)
        freed = max(0, after - before)
        if failures:
            text = f"{len(failures)} 个还原点没能删除", f"{len(failures)} restore points remain"
            return ActionResult(item.id, Outcome.PARTIAL, freed, Text(*text))
        return ActionResult(item.id, Outcome.DONE, freed)


VOLUME_CACHES = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\VolumeCaches"
PREVIOUS_INSTALLS = "Previous Installations"
PREVIOUS_INSTALLS_KEY = VOLUME_CACHES + "\\" + PREVIOUS_INSTALLS
SAGE_ID = 7341  # an unusual slot; every other handler's flag for it is cleared first
STATE_FLAGS = f"StateFlags{SAGE_ID:04d}"


class WindowsOldAction:
    """Removes Windows.old through Windows' own Disk Cleanup (cleanmgr)."""

    needs_admin = True

    def system_root(self, env: ExecEnv) -> Path:
        return Path(f"{env.system_drive}:\\")

    def run(self, item: PlanItem, env: ExecEnv) -> ActionResult:
        if not env.is_elevated:
            return _no_admin(item)
        # Make sure this slot selects ONLY "Previous Installations": a handler such as
        # DownloadsFolder left enabled for the slot would delete the user's Downloads.
        for name in env.registry.subkeys(VOLUME_CACHES):
            if name.lower() != PREVIOUS_INSTALLS.lower():
                env.registry.delete_value(VOLUME_CACHES + "\\" + name, STATE_FLAGS)
        before = env.free_bytes(env.system_drive)
        try:
            env.registry.set_dword(PREVIOUS_INSTALLS_KEY, STATE_FLAGS, 2)
            result = env.runner.run(cleanmgr(), [f"/sagerun:{SAGE_ID}"], 3600)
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


def data_dir(env: ExecEnv) -> Path:
    """CryoSpace's data folder for the user the plan belongs to (the elevated copy may run
    as another administrator account)."""
    import os

    if env.profile is not None:
        return env.profile / "AppData" / "Local" / "CryoSpace"
    return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "CryoSpace"


def _scan_ctx(env: ExecEnv) -> ScanContext:
    """The scan's view of this machine for the user the plan belongs to."""
    import os

    local = str(data_dir(env).parent)
    scan_env = {k: v for k in ("PROGRAMFILES", "PROGRAMFILES(X86)") if (v := os.environ.get(k))}
    scan_env["LOCALAPPDATA"] = local
    scan_env["SYSTEMDRIVE"] = f"{env.system_drive}:"
    return ScanContext(
        drive=env.system_drive,
        env=scan_env,
        is_elevated=env.is_elevated,
        runner=env.runner,
        steam_root=env.steam_root,
    )


def software_folders(env: ExecEnv) -> list[Path]:
    """The program folders to compress, derived here from the exclusion rules — never taken
    from the plan, so a tampered plan can't point an elevated copy elsewhere."""
    from cryospace.sources.software import SoftwareCompressionEstimateSource

    steam_root = str(env.steam_root).lower() if env.steam_root else None
    return [
        f
        for f in SoftwareCompressionEstimateSource.load_default().program_folders(_scan_ctx(env))
        if str(f).lower() != steam_root
    ]


def drive_scope(drive: str, env: ExecEnv) -> DriveScope:
    """What one-click compression covers on ``drive`` without admin rights: derived here,
    never taken from the plan."""
    from cryospace.compress import scope
    from cryospace.settings import Settings
    from cryospace.sources.software import SoftwareCompressionEstimateSource

    settings = Settings.load(data_dir(env) / "settings.json")
    source = SoftwareCompressionEstimateSource.load_default()
    return scope.drive_scope(
        drive,
        source.other_drive_folders(drive, _scan_ctx(env)),
        steam.load_games(env.steam_root) if env.steam_root else [],
        settings.extra_folders,
    )


class CompressSoftwareAction:
    """Transparent compression of installed programs (spec §6A)."""

    needs_admin = True  # Program Files

    def run(self, item: PlanItem, env: ExecEnv) -> ActionResult:
        from cryospace.compress.software import compress_program, soft_key
        from cryospace.compress.state import State
        from cryospace.settings import Settings

        if not env.is_elevated:
            return _no_admin(item)
        folder = data_dir(env)
        state = State.load(folder / "compressed.json")
        settings = Settings.load(folder / "settings.json")
        running = win32.running_exe_paths()
        saved = compressed = skipped_running = 0
        for program in software_folders(env):
            result = compress_program(
                program, settings.mode_for(soft_key(program)), state, running, now=env.now
            )
            if result.outcome == "compressed":
                compressed += 1
                saved += result.saved
            elif result.outcome == "skipped_running":
                skipped_running += 1
        if compressed == 0:
            return ActionResult(
                item.id, Outcome.SKIPPED, None, Text("没有需要压缩的软件", "nothing to compress")
            )
        if skipped_running:
            return ActionResult(
                item.id,
                Outcome.PARTIAL,
                saved,
                Text(
                    f"{skipped_running} 个正在运行的软件已跳过",
                    f"{skipped_running} running programs were skipped",
                ),
            )
        return ActionResult(item.id, Outcome.DONE, saved)


class CompressDriveAction:
    """One-click compression of one drive (``compress-drive-<letter>``): its Steam games,
    the folders the user added there, and programs in that drive's own Program Files.
    Runs without admin rights; the system drive's program folders are ``compress-software``.
    """

    needs_admin = False

    def run(self, item: PlanItem, env: ExecEnv) -> ActionResult:
        from cryospace.compress import scope
        from cryospace.compress.folders import refusal_here
        from cryospace.compress.state import State
        from cryospace.settings import Settings

        drive = scope.drive_of_item(item.id)
        if drive is None:
            return ActionResult(item.id, Outcome.FAILED, None, Text("未知的盘", "unknown drive"))
        folder = data_dir(env)
        results = scope.compress_drive(
            drive_scope(drive, env),
            Settings.load(folder / "settings.json"),
            State.load(folder / "compressed.json"),
            win32.running_exe_paths(),
            refusal_here,
            now=env.now,
        )
        done = [r for r in results if r.outcome == "compressed"]
        problems = sum(r.outcome in scope.PROBLEMS for r in results)
        slow = sum(r.outcome in ("skipped_low_saving", "reverted_slow") for r in results)
        notes = []
        if problems:
            notes.append(
                Text(
                    f"{problems} 项这次没能压缩（正在运行、正在更新或空间不够测速）",
                    f"{problems} could not be compressed now (running, updating or no room "
                    "to benchmark)",
                )
            )
        if slow:
            notes.append(
                Text(
                    f"{slow} 款游戏压缩后会变慢或省不了多少，保持原样",
                    f"{slow} games would load slower or save too little; left as they are",
                )
            )
        message = (
            Text("；".join(n.zh for n in notes), "; ".join(n.en for n in notes)) if notes else None
        )
        saved = sum(r.saved for r in done)
        if not done:
            return ActionResult(item.id, Outcome.SKIPPED, None, message or scope.NOTHING)
        return ActionResult(item.id, Outcome.PARTIAL if problems else Outcome.DONE, saved, message)


def _move_result(item: PlanItem, result: MoveResult, reason: Text | None) -> ActionResult:
    from cryospace.transfer import service

    message = Text(service.describe(result, "zh", reason), service.describe(result, "en", reason))
    if result.ok:
        freed = result.bytes if result.outcome == "moved" else None
        return ActionResult(item.id, Outcome.DONE, freed, message)
    failed = result.outcome in ("copy_failed", "verify_failed")
    return ActionResult(item.id, Outcome.FAILED if failed else Outcome.SKIPPED, None, message)


class TransferRootAction:
    """``transfer-root-<letter>``: make the folder for moved things on a drive whose top level
    only administrators may write to. Nothing but the drive letter is taken from the plan."""

    needs_admin = True

    def run(self, item: PlanItem, env: ExecEnv) -> ActionResult:
        from cryospace.transfer import service

        letter = item.id.removeprefix("transfer-root-").upper()
        usable = len(letter) == 1 and letter.isalpha() and letter in win32.fixed_drives()
        if not env.is_elevated:
            return _no_admin(item)
        if usable and service.prepare_user_root(letter):
            return ActionResult(item.id, Outcome.DONE, None)
        return ActionResult(
            item.id, Outcome.FAILED, None, Text("没能建好目标文件夹", "could not make the folder")
        )


class TransferOutAction:
    """``transfer-out-<n>`` with paths (folder, target drive): move a folder the user may not
    move alone (Program Files). The folder is judged again here by the same rules as in the
    window, and the destination path is built here, never taken from the plan."""

    needs_admin = True

    def run(self, item: PlanItem, env: ExecEnv) -> ActionResult:
        from cryospace.transfer import service
        from cryospace.transfer.candidates import Places
        from cryospace.transfer.mover import Journal

        if not env.is_elevated:
            return _no_admin(item)
        if len(item.paths) != 2:
            return ActionResult(item.id, Outcome.FAILED, None, Text("计划有误", "bad plan"))
        folder = data_dir(env)
        result, reason = service.move_out(
            Path(item.paths[0]),
            item.paths[1],
            Places.here(env.profile),
            Journal.load(folder / "transfers.json"),
            elevated=True,
            state_path=folder / "compressed.json",
        )
        return _move_result(item, result, reason)


class TransferBackAction:
    """``transfer-back-<n>`` with paths (folder,): bring back a folder moved with admin rights.
    Only a journal entry whose destination is where CryoSpace itself would have put the
    folder is acted on."""

    needs_admin = True

    def run(self, item: PlanItem, env: ExecEnv) -> ActionResult:
        from cryospace.transfer import service
        from cryospace.transfer.candidates import Places
        from cryospace.transfer.mover import Journal

        if not env.is_elevated:
            return _no_admin(item)
        if len(item.paths) != 1:
            return ActionResult(item.id, Outcome.FAILED, None, Text("计划有误", "bad plan"))
        result, reason = service.move_home(
            Path(item.paths[0]),
            Places.here(env.profile),
            Journal.load(data_dir(env) / "transfers.json"),
        )
        return _move_result(item, result, reason)


_ACTIONS: dict[str, Action] = {
    "user-temp": FileCleanAction(),
    "crash-dumps": FileCleanAction(),
    "pip-cache": FileCleanAction(),
    "npm-cache": FileCleanAction(),
    "installer-leftovers": FileCleanAction(),
    "shader-nvidia": FileCleanAction(),
    "shader-amd": FileCleanAction(),
    "shader-d3d": FileCleanAction(),
    "windows-temp": FileCleanAction(
        needs_admin=True, fixed=lambda: (_windows_folder("Temp")(), 24)
    ),
    "wu-download": FileCleanAction(
        needs_admin=True,
        fixed=lambda: (_windows_folder("SoftwareDistribution", "Download")(), 72),
    ),
    "delivery-opt": CommandAction(
        lambda env: _powershell("Delete-DeliveryOptimizationCache -Force")
    ),
    "hiberfil-reduced": CommandAction(lambda env: [powercfg(), "/h", "/type", "reduced"]),
    "compact-os": CommandAction(lambda env: [compact(), "/compactos:always"], timeout=3600),
    "winsxs-cleanup": CommandAction(
        lambda env: [dism(), "/Online", "/Cleanup-Image", "/StartComponentCleanup", "/ResetBase"],
        timeout=3600,
    ),
    "restore-points": RestorePointsAction(),
    "compress-software": CompressSoftwareAction(),
}

# Ids that get a per-library suffix such as "-e" or "-e2".
_PREFIXED: dict[str, Callable[[], Action]] = {
    "steam-downloading-": SteamFileCleanAction,
    "shader-steam-": SteamFileCleanAction,
    "compress-drive-": CompressDriveAction,
    "transfer-root-": TransferRootAction,
    "transfer-out-": TransferOutAction,
    "transfer-back-": TransferBackAction,
}


def action_for(item_id: str) -> Action | None:
    """The action for a checklist item, or ``None`` if it can't be done in this version."""
    if item_id == "windows-old":
        return WindowsOldAction()
    if item_id.startswith("uninstall-") and item_id.removeprefix("uninstall-").isdigit():
        from cryospace.clean.uninstall import UninstallAction

        return UninstallAction()
    if item_id in _ACTIONS:
        return _ACTIONS[item_id]
    for prefix, make in _PREFIXED.items():
        if item_id.startswith(prefix):
            return make()
    return None


def steam_is_running(runner: CommandRunner | None = None) -> bool:
    """True if Steam is running — and also if we can't tell (fail closed)."""
    from cryospace.model import ProcessCommandRunner

    result = (runner or ProcessCommandRunner()).run(
        tasklist(), ["/FI", "IMAGENAME eq steam.exe", "/NH"], 15
    )
    if not result.ok:
        return True
    return "steam.exe" in result.stdout.lower()
