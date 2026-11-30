"""The GUI's door to the engine. Tests replace it with fakes; nothing real runs in tests."""

from __future__ import annotations

import contextlib
import dataclasses
import os
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from cryospace import steam
from cryospace.clean.actions import ActionResult, Outcome
from cryospace.clean.executor import RunResult
from cryospace.compress.software import TargetResult
from cryospace.compress.state import State
from cryospace.model import ScanContext, Text
from cryospace.scanner import ScanReport
from cryospace.steam_cloud import CloudStatus

if TYPE_CHECKING:
    from cryospace.gui.pages.compress import CompressServices
    from cryospace.gui.pages.settings import ProtectionServices

EmergencyStep = Callable[[Callable[[str], None]], str]


BACKUP_FAILED = Text(
    "存档备份失败，这款游戏这次没有卸载", "the save backup failed, so it was not uninstalled"
)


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
    skipped = [
        ActionResult(item_id, Outcome.SKIPPED, None, BACKUP_FAILED)
        for item_id in selected
        if item_id in failed
    ]
    remaining = [i for i in selected if i not in failed]
    if not remaining:
        free = {report.drive.drive: report.drive.free_bytes}
        return RunResult(report.drive.drive, skipped, free, free, False)
    plan = build_plan(report, remaining, ctx.steam_root, cli._profile())
    env = cli.env_for_plan(plan, ctx.is_elevated)
    env.wait_user = wait_user
    run = executor.run_plan(plan, env, cli.launcher)
    run = dataclasses.replace(run, results=[*run.results, *skipped])
    with contextlib.suppress(OSError):
        history.record(run.results, cli._titles(report), cli.history_path())
    return run


def _cloud_statuses(report: ScanReport, ctx: ScanContext) -> dict[str, CloudStatus]:
    from cryospace import cli

    return cli._cloud_statuses(report, ctx.steam_root)


def app_language() -> str:
    """The language the window shows: the one chosen in Settings, else Windows'."""
    from cryospace.cli import default_lang
    from cryospace.settings import Settings

    chosen = Settings.load().language
    return chosen if chosen in ("zh", "en") else default_lang()


def _lookup(text: str) -> tuple[str, int] | None:
    """A store link or app id → (game name, required bytes), or None."""
    from cryospace.store import fetch_requirement, parse_app_id

    app_id = parse_app_id(text)
    if app_id is None:
        return None
    info = fetch_requirement(app_id)
    if info is None:
        return None
    return (info.name_zh if app_language() == "zh" else info.name_en, info.bytes)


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


def real_compress_services() -> CompressServices:
    from cryospace.gui.pages.compress import CompressServices

    return CompressServices(
        programs=_programs,
        games=_games,
        state=_state,
        compress_all=_compress_all,
        decompress=_decompress,
    )


def _programs() -> list[Path]:
    from cryospace import cli

    return cli.software_folders_here()


def _games() -> list[steam.SteamGame]:
    root = steam.find_steam_root()
    return steam.load_games(root) if root else []


def _state() -> State:
    return State.load()


def _compress_all(progress: Callable[[str], None]) -> list[str]:
    """Programs through the elevated plan (Program Files needs admin), then each Steam game
    in-process with its own benchmark — the same as `cryospace compress`."""
    from datetime import UTC, datetime

    from cryospace import checklist, cli, win32
    from cryospace.clean import executor
    from cryospace.clean.plan import CleanPlan, PlanItem
    from cryospace.compress import games
    from cryospace.display import gb
    from cryospace.settings import Settings

    lang = app_language()
    lines: list[str] = []
    title = Text("压缩已安装的软件", "Compress installed software")
    root = steam.find_steam_root()
    plan = CleanPlan(
        os.environ.get("SYSTEMDRIVE", "C:")[:1].upper(),
        [PlanItem("compress-software", title, (), 0, False)],
        datetime.now(UTC),
        str(root) if root else None,
        str(cli._profile()) if cli._profile() else None,
    )
    progress(title.for_lang(lang) + "…")
    run = executor.run_plan(plan, cli.env_for_plan(plan, cli.is_admin()), cli.launcher)
    for r in run.results:
        freed = f" {gb(r.freed_bytes)}" if r.freed_bytes else ""
        line = f"{title.for_lang(lang)}: {checklist.OUTCOME_TEXT[r.outcome].for_lang(lang)}{freed}"
        lines.append(line)
        progress(line)
    settings, state = Settings.load(), State.load()
    running = win32.running_exe_paths()
    for game in _games():
        progress(f"{game.name}…")
        result = games.compress_game(
            game, settings.mode_for(games.game_key(game.app_id)), state, running
        )
        line = cli.target_line(game.name, result, lang)
        lines.append(line)
        progress(line)
    return lines


def _decompress(key: str) -> TargetResult | None:
    from cryospace.compress import software

    return software.decompress_target(key, State.load())


def real_protection_services(lang: str) -> ProtectionServices:
    from cryospace.gui.pages.settings import ProtectionServices

    def daily_on() -> bool:
        from cryospace.guard import task

        return task.installed()[task.DAILY]

    def emergency_in_place() -> bool:
        from cryospace.guard import emergency

        return emergency.exists()

    def turn_on() -> bool:
        from cryospace.guard import emergency, task

        emergency.ensure_emergency_file()
        return task.install_daily(task.guard_command())

    def turn_off() -> None:
        from cryospace.guard import task

        task.uninstall()

    def undoable() -> list[tuple[str, str]]:
        from cryospace.clean import history

        return [(e.item_id, e.title.for_lang(lang)) for e in history.undoable()]

    def undo(item_id: str) -> bool:
        from cryospace import cli
        from cryospace.clean import history
        from cryospace.clean.actions import Outcome
        from cryospace.model import ProcessCommandRunner

        for entry in history.undoable():
            if entry.item_id == item_id:
                outcome = history.undo(
                    entry, ProcessCommandRunner(), cli.is_admin(), cli.launcher, cli.history_path()
                )
                return outcome is Outcome.DONE
        return False

    return ProtectionServices(daily_on, emergency_in_place, turn_on, turn_off, undoable, undo)


def real_emergency_steps(engine: Engine, lang: str) -> list[EmergencyStep]:
    """Emergency mode (spec section 6B), step by step. Nothing here writes reports."""
    from cryospace import checklist
    from cryospace.display import gb
    from cryospace.guard import check, emergency
    from cryospace.model import Category

    zh = lang == "zh"

    def release(progress: Callable[[str], None]) -> str:
        freed = emergency.release_emergency_file()
        if freed:
            return f"① 已释放救急空间 {gb(freed)}" if zh else f"1. Released {gb(freed)}"
        return "① 没有救急空间文件" if zh else "1. No emergency file"

    def clean_safe(progress: Callable[[str], None]) -> str:
        drive = os.environ.get("SYSTEMDRIVE", "C:")[:1].upper()
        ctx, report = engine.scan(drive)
        safe = [
            i.id
            for i in report.items
            if i.category is Category.SAFE_DELETE and checklist.is_available(i)
        ]
        if not safe:
            return "② 没有可清理的缓存" if zh else "2. No caches to clear"
        run = engine.clean(report, ctx, safe, [], lambda text: None)
        freed = run.freed_on(drive)
        return f"② 清理缓存，腾出 {gb(freed)}" if zh else f"2. Cleared caches: {gb(freed)}"

    def compress(progress: Callable[[str], None]) -> str:
        from cryospace import cli

        report = check.run_guard(cli.real_guard_env())
        count = len(report.compressed)
        return f"③ 压缩了 {count} 个软件" if zh else f"3. Compressed {count} programs"

    def decide(progress: Callable[[str], None]) -> str:
        return (
            "④ 如果还不够，接下来会打开清单"
            if zh
            else "4. If still short, the checklist opens next"
        )

    def recreate(progress: Callable[[str], None]) -> str:
        if emergency.ensure_emergency_file(free=engine.system_free()):
            return "⑤ 已重新建立救急空间" if zh else "5. Emergency space re-created"
        return (
            "⑤ 空间还不够，暂时不重建救急空间" if zh else "5. Not enough room to re-create it yet"
        )

    return [release, clean_safe, compress, decide, recreate]
