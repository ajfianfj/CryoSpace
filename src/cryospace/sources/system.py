"""System-level items. All of them free the system drive and are never pre-checked."""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterator
from pathlib import Path

from cryospace import win32
from cryospace.clean.actions import dism, powershell
from cryospace.model import Category, ScanContext, ScanItem, ScanSource, Status, Text
from cryospace.sizer import measure

SystemSource = ScanSource

COMPACT_OS_ESTIMATE = 2_500_000_000


def _item(
    ctx: ScanContext,
    item_id: str,
    title: Text,
    explanation: Text,
    size: int | None,
    status: Status,
    *,
    permanent: bool,
    caveat: Text | None = None,
) -> ScanItem:
    return ScanItem(
        id=item_id,
        category=Category.SYSTEM,
        title=title,
        explanation=explanation,
        bytes=size,
        status=status,
        default_checked=False,
        permanent=permanent,
        frees_drive=ctx.system_drive,
        caveat=caveat,
    )


def _sysdrive_root(ctx: ScanContext) -> Path:
    raw = ctx.env.get("SYSTEMDRIVE", "C:")
    return Path(raw + "\\" if raw.endswith(":") else raw)


class HibernationSource:
    """Shrinking hiberfil.sys to the "reduced" type keeps fast startup but frees space."""

    TITLE = Text("缩小休眠文件", "Shrink the hibernation file")
    EXPLANATION = Text(
        "休眠文件按内存大小预留了空间；改成精简模式后快速启动仍然可用，只是不能手动休眠。",
        "Windows reserves space for hibernation based on your RAM; the reduced mode keeps "
        "fast startup working but disables manual hibernate.",
    )

    def scan(self, ctx: ScanContext) -> Iterator[ScanItem]:
        size = self._hiberfil_size(_sysdrive_root(ctx))
        ram = ctx.total_ram
        if size is None or ram <= 0 or size <= 0.3 * ram:
            return
        saving = size - int(0.2 * ram)
        yield _item(
            ctx,
            "hiberfil-reduced",
            self.TITLE,
            self.EXPLANATION,
            saving,
            Status.ESTIMATED,
            permanent=False,
        )

    @staticmethod
    def _hiberfil_size(root: Path) -> int | None:
        # hiberfil.sys is locked, so read its size from the directory listing.
        try:
            with os.scandir(root) as it:
                for entry in it:
                    if entry.name.lower() == "hiberfil.sys":
                        return entry.stat(follow_symlinks=False).st_size
        except OSError:
            return None
        return None


class WindowsOldSource:
    TITLE = Text("旧版 Windows（Windows.old）", "Previous Windows installation (Windows.old)")
    EXPLANATION = Text(
        "升级 Windows 时留下的旧系统备份，删掉后就不能退回旧版本了。",
        "A backup of your old Windows kept after an upgrade; deleting it means you can no "
        "longer roll back.",
    )

    def scan(self, ctx: ScanContext) -> Iterator[ScanItem]:
        folder = _sysdrive_root(ctx) / "Windows.old"
        if not folder.is_dir():
            return
        r = measure(folder, dedupe_hardlinks=True)
        if r.access_denied:
            if not ctx.is_elevated:
                yield _item(
                    ctx,
                    "windows-old",
                    self.TITLE,
                    self.EXPLANATION,
                    None,
                    Status.NEEDS_ADMIN,
                    permanent=True,
                )
            return
        if r.bytes == 0:
            return
        status = Status.PARTIAL if r.partial else Status.MEASURED
        yield _item(
            ctx, "windows-old", self.TITLE, self.EXPLANATION, r.bytes, status, permanent=True
        )


class RestorePointSource:
    TITLE = Text("系统还原点", "System restore points")
    EXPLANATION = Text(
        "Windows 定期保存的系统快照，用来在出问题时恢复；删除后无法再恢复到这些时间点。",
        "Snapshots Windows saves so you can undo system changes; deleting them removes "
        "those restore points.",
    )

    @staticmethod
    def command(system_drive: str) -> str:
        """Shadow storage used on the system volume only (not on other drives)."""
        letter = system_drive[:1].upper()
        return (
            f"$v = (Get-CimInstance Win32_Volume -Filter \"DriveLetter='{letter}:'\").DeviceID; "
            "(Get-CimInstance Win32_ShadowStorage | "
            "Where-Object { $_.Volume.DeviceID -eq $v } | "
            "Measure-Object UsedSpace -Sum).Sum"
        )

    def scan(self, ctx: ScanContext) -> Iterator[ScanItem]:
        if not ctx.is_elevated:
            yield _item(
                ctx,
                "restore-points",
                self.TITLE,
                self.EXPLANATION,
                None,
                Status.NEEDS_ADMIN,
                permanent=True,
            )
            return
        result = ctx.runner.run(
            powershell(),
            ["-NoProfile", "-NonInteractive", "-Command", self.command(ctx.system_drive)],
            60,
        )
        text = result.stdout.strip()
        if result.ok and text == "":
            return  # no shadow storage at all
        if not result.ok or not text.isdigit():
            yield _item(
                ctx,
                "restore-points",
                self.TITLE,
                self.EXPLANATION,
                None,
                Status.NOT_MEASURED,
                permanent=True,
            )
            return
        if int(text) == 0:
            return
        yield _item(
            ctx,
            "restore-points",
            self.TITLE,
            self.EXPLANATION,
            int(text),
            Status.MEASURED,
            permanent=True,
        )


_SIZE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(bytes|字节|KB|MB|GB|TB)\b", re.IGNORECASE)
_UNITS = {"bytes": 1, "字节": 1, "kb": 1024, "mb": 1024**2, "gb": 1024**3, "tb": 1024**4}


def parse_dism_reclaimable(output: str) -> int | None:
    """Sum "Backups and Disabled Features" + "Cache and Temporary Data".

    DISM's labels are translated, so we rely on the order of the size values instead:
    explorer size, actual size, shared with Windows, backups, cache.
    """
    sizes = [
        int(float(num.replace(",", ".")) * _UNITS[unit.lower()])
        for num, unit in _SIZE.findall(output)
    ]
    if len(sizes) < 5:
        return None
    return sizes[3] + sizes[4]


class ComponentStoreSource:
    TITLE = Text("系统组件旧版本（WinSxS）", "Old system components (WinSxS)")
    EXPLANATION = Text(
        "Windows 更新后保留的旧组件，清理后无法卸载已经安装的更新。",
        "Old component versions kept after updates; after cleanup, installed updates can no "
        "longer be uninstalled.",
    )
    NOT_DEEP = Text("测量需要几分钟，加 --deep 参数测量。", "Takes minutes to measure; use --deep.")

    def __init__(self, deep: bool) -> None:
        self.deep = deep

    def scan(self, ctx: ScanContext) -> Iterator[ScanItem]:
        if not self.deep:
            yield _item(
                ctx,
                "winsxs-cleanup",
                self.TITLE,
                self.EXPLANATION,
                None,
                Status.NOT_MEASURED,
                permanent=True,
                caveat=self.NOT_DEEP,
            )
            return
        if not ctx.is_elevated:
            yield _item(
                ctx,
                "winsxs-cleanup",
                self.TITLE,
                self.EXPLANATION,
                None,
                Status.NEEDS_ADMIN,
                permanent=True,
            )
            return
        result = ctx.runner.run(
            dism(), ["/Online", "/Cleanup-Image", "/AnalyzeComponentStore"], 600
        )
        size = parse_dism_reclaimable(result.stdout) if result.ok else None
        if size is None:
            yield _item(
                ctx,
                "winsxs-cleanup",
                self.TITLE,
                self.EXPLANATION,
                None,
                Status.NOT_MEASURED,
                permanent=True,
            )
        elif size > 0:
            yield _item(
                ctx,
                "winsxs-cleanup",
                self.TITLE,
                self.EXPLANATION,
                size,
                Status.MEASURED,
                permanent=True,
            )


class CompactOsSource:
    TITLE = Text("压缩系统文件（CompactOS）", "Compress Windows itself (CompactOS)")
    EXPLANATION = Text(
        "用 Windows 自带功能透明压缩系统文件，随时可以撤销，一般感觉不到变慢。",
        "Uses a built-in Windows feature to compress system files transparently; reversible "
        "and usually unnoticeable.",
    )

    def __init__(self, is_external: Callable[[Path], bool | None] = win32.wof_is_external) -> None:
        self.is_external = is_external

    def scan(self, ctx: ScanContext) -> Iterator[ScanItem]:
        windir = ctx.env.get("WINDIR")
        if not windir:
            return
        state = self.is_external(Path(windir) / "System32" / "ntoskrnl.exe")
        if state is None:
            yield _item(
                ctx,
                "compact-os",
                self.TITLE,
                self.EXPLANATION,
                None,
                Status.NOT_MEASURED,
                permanent=False,
            )
        elif not state:
            yield _item(
                ctx,
                "compact-os",
                self.TITLE,
                self.EXPLANATION,
                COMPACT_OS_ESTIMATE,
                Status.ESTIMATED,
                permanent=False,
            )


def default_sources(deep: bool) -> list[ScanSource]:
    return [
        HibernationSource(),
        WindowsOldSource(),
        RestorePointSource(),
        ComponentStoreSource(deep),
        CompactOsSource(),
    ]
