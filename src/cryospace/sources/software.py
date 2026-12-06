"""Estimate how much transparent compression of installed software would free."""

from __future__ import annotations

import fnmatch
import json
import os
from collections.abc import Callable, Iterable, Iterator
from importlib import resources
from pathlib import Path

from cryospace import steam
from cryospace.model import Category, ScanContext, ScanItem, Status, Text
from cryospace.sizer import is_reparse_dir, measure

# Median XPRESS16K saving on ordinary software in the 2026-11-14 benchmark, rounded down.
SOFTWARE_RATIO = 0.45
# A folder whose on-disk size is under 75% of its file lengths is already compressed.
ALREADY_COMPRESSED = 0.75

# Vendor folders whose sub-folders are separate products.
VENDOR_FOLDERS = frozenset({"microsoft", "google", "tencent"})

TITLE = Text("压缩已安装的软件", "Compress installed software")
EXPLANATION = Text(
    "用 Windows 自带的透明压缩缩小软件，打开方式不变，实测大多数软件启动反而更快（这是按"
    "“更快”模式的估算）。",
    "Shrinks programs with Windows' built-in transparent compression; they open the same "
    'way and most actually start faster in our tests (estimate for the "faster" mode).',
)


def never_keys(ctx: ScanContext) -> Callable[[str], bool]:
    """True for keys on the user's "do not compress" list (read from the scanned profile)."""
    from cryospace.settings import Settings

    local = ctx.expand("%LOCALAPPDATA%")
    settings = Settings.load(local / "CryoSpace" / "settings.json") if local else Settings()
    return lambda key: settings.mode_for(key) == "never"


class SoftwareCompressionEstimateSource:
    def __init__(self, exclusions: Iterable[str]) -> None:
        self.exclusions = [p.replace("\\", "/").lower() for p in exclusions]

    @staticmethod
    def load_default() -> SoftwareCompressionEstimateSource:
        raw = resources.files("cryospace").joinpath("data/software_exclusions.json")
        return SoftwareCompressionEstimateSource(json.loads(raw.read_text("utf-8"))["patterns"])

    def is_excluded(self, relative: str) -> bool:
        rel = relative.replace("\\", "/").lower()
        return any(fnmatch.fnmatchcase(rel, pattern) for pattern in self.exclusions)

    def program_folders(self, ctx: ScanContext) -> Iterator[Path]:
        bases = [
            ctx.expand("%PROGRAMFILES%"),
            ctx.expand("%PROGRAMFILES(X86)%"),
            ctx.expand("%LOCALAPPDATA%\\Programs"),
        ]
        yield from self.folders_under(b for b in bases if b is not None)

    def folders_under(self, bases: Iterable[Path]) -> Iterator[Path]:
        """The program folders inside ``bases``, minus the excluded ones."""
        seen: set[str] = set()
        for base in bases:
            if str(base).lower() in seen or not base.is_dir():
                continue
            seen.add(str(base).lower())
            yield from self._children(base, "")

    def other_drive_folders(self, drive: str, ctx: ScanContext) -> list[Path]:
        """Programs in ``drive``'s own "Program Files" folders. Empty for the system drive
        (its program folders need admin rights and are ``program_folders``)."""
        letter = drive[:1].upper()
        if letter == ctx.system_drive:
            return []
        system = {
            os.path.normcase(str(b))
            for b in (ctx.expand("%PROGRAMFILES%"), ctx.expand("%PROGRAMFILES(X86)%"))
            if b is not None
        }
        bases = [Path(rf"{letter}:\Program Files"), Path(rf"{letter}:\Program Files (x86)")]
        steam_root = str(ctx.steam_root).lower() if ctx.steam_root else None
        return [
            f
            for f in self.folders_under(b for b in bases if os.path.normcase(str(b)) not in system)
            if str(f).lower() != steam_root
        ]

    def _children(self, folder: Path, prefix: str) -> Iterator[Path]:
        try:
            children = sorted(p for p in folder.iterdir() if p.is_dir() and not is_reparse_dir(p))
        except OSError:
            return
        for child in children:
            rel = f"{prefix}{child.name}"
            if self.is_excluded(rel):
                continue
            if not prefix and child.name.lower() in VENDOR_FOLDERS:
                yield from self._children(child, rel + "/")
            else:
                yield child

    def scan(self, ctx: ScanContext) -> Iterator[ScanItem]:
        base = ctx.expand("%PROGRAMFILES%")
        drive = (steam.drive_letter(base) if base else "") or ctx.system_drive
        if ctx.drive.upper() != drive:
            return  # each drive's checklist only offers what frees that drive
        from cryospace.compress.software import soft_key

        never = never_keys(ctx)
        steam_root = str(ctx.steam_root).lower() if ctx.steam_root else None
        total = 0
        for folder in self.program_folders(ctx):
            if steam_root and str(folder).lower() == steam_root:
                continue
            if never(soft_key(folder)):
                continue  # on the "do not compress" list
            r = measure(folder)
            if r.logical_bytes and r.bytes < ALREADY_COMPRESSED * r.logical_bytes:
                continue  # already compressed (by CryoSpace, CompactGUI, compact.exe…)
            total += r.bytes
        estimate = int(total * SOFTWARE_RATIO)
        if estimate <= 0:
            return
        yield ScanItem(
            id="compress-software",
            category=Category.COMPRESSION,
            title=TITLE,
            explanation=EXPLANATION,
            bytes=estimate,
            status=Status.ESTIMATED,
            default_checked=True,
            permanent=False,
            frees_drive=drive,
        )
