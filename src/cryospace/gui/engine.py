"""The GUI's door to the engine. Tests replace it with fakes; nothing real runs in tests."""

from __future__ import annotations

import contextlib
import os
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field

from cryospace.clean.executor import RunResult
from cryospace.model import ScanContext, Text
from cryospace.scanner import ScanReport
from cryospace.steam_cloud import CloudStatus


def _clean(
    report: ScanReport,
    ctx: ScanContext,
    selected: list[str],
    backups: list[str],
    wait_user: Callable[[Text], None],
) -> RunResult:
    """The same steps as the CLI: back up saves (a failed backup drops that game), build the
    plan, run it with one UAC prompt at most, remember what can be undone."""
    from cryospace import cli
    from cryospace.clean import executor, history
    from cryospace.clean.plan import build_plan

    failed = cli._backup(report, ctx, backups, "zh")
    remaining = [i for i in selected if i not in failed]
    plan = build_plan(report, remaining, ctx.steam_root, cli._profile())
    env = cli.env_for_plan(plan, ctx.is_elevated)
    env.wait_user = wait_user
    run = executor.run_plan(plan, env, cli.launcher)
    with contextlib.suppress(OSError):
        history.record(run.results, cli._titles(report), cli.history_path())
    return run


def _cloud_statuses(report: ScanReport, ctx: ScanContext) -> dict[str, CloudStatus]:
    from cryospace import cli

    return cli._cloud_statuses(report, ctx.steam_root)


def _lookup(text: str) -> tuple[str, int] | None:
    """A store link or app id → (game name, required bytes), or None."""
    from cryospace import cli
    from cryospace.store import fetch_requirement, parse_app_id

    app_id = parse_app_id(text)
    if app_id is None:
        return None
    info = fetch_requirement(app_id)
    if info is None:
        return None
    return (info.name_zh if cli.default_lang() == "zh" else info.name_en, info.bytes)


@dataclass
class Engine:
    scan: Callable[[str], tuple[ScanContext, ScanReport]]
    drives: Callable[[], list[str]]
    system_free: Callable[[], int]
    default_drive: Callable[[], str]
    clean: Callable[..., RunResult] = field(default=_clean)
    cloud_statuses: Callable[[ScanReport, ScanContext], dict[str, CloudStatus]] = field(
        default=_cloud_statuses
    )
    lookup: Callable[[str], tuple[str, int] | None] = field(default=_lookup)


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
