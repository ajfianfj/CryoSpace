"""The GUI's door to the engine. Tests replace it with fakes; nothing real runs in tests."""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable
from dataclasses import dataclass

from cryospace.model import ScanContext
from cryospace.scanner import ScanReport


@dataclass
class Engine:
    scan: Callable[[str], tuple[ScanContext, ScanReport]]
    drives: Callable[[], list[str]]
    system_free: Callable[[], int]
    default_drive: Callable[[], str]


def _scan(drive: str) -> tuple[ScanContext, ScanReport]:
    from cryospace import cli
    from cryospace.scanner import Scanner

    ctx = ScanContext.for_current_machine(drive)
    return ctx, cli.with_reserve(Scanner.create_default(False).run(ctx), drive)


def _drives() -> list[str]:
    """The system drive plus every drive with a Steam library, if present."""
    from cryospace import steam

    system = os.environ.get("SYSTEMDRIVE", "C:")[:1].upper()
    found = [system]
    root = steam.find_steam_root()
    for lib in steam.load_library_paths(root) if root else []:
        letter = steam.drive_letter(lib)
        if letter and letter not in found and os.path.exists(f"{letter}:\\"):
            found.append(letter)
    return sorted(found)


def _system_free() -> int:
    return shutil.disk_usage(f"{os.environ.get('SYSTEMDRIVE', 'C:')[:1]}:\\").free


def _default_drive() -> str:
    from cryospace import cli

    return cli.default_drive()


def real_engine() -> Engine:
    return Engine(
        scan=_scan, drives=_drives, system_free=_system_free, default_drive=_default_drive
    )
