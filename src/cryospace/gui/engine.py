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
    """Every local hard drive, plus the system drive and any drive with a Steam library."""
    from cryospace import steam, win32

    found = {os.environ.get("SYSTEMDRIVE", "C:")[:1].upper(), *win32.fixed_drives()}
    root = steam.find_steam_root()
    for lib in steam.load_library_paths(root) if root else []:
        letter = steam.drive_letter(lib)
        if letter and os.path.exists(f"{letter}:\\"):
            found.add(letter)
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
        check_folder=_check_folder,
    )


def _programs() -> list[Path]:
    from cryospace import cli

    return [*cli.software_folders_here(), *_other_drive_programs()]


def _other_drive_programs() -> list[Path]:
    """Programs in other drives' own "Program Files" folders (no admin rights needed)."""
    from cryospace import win32
    from cryospace.sources.software import SoftwareCompressionEstimateSource

    system = os.environ.get("SYSTEMDRIVE", "C:")[:1].upper()
    ctx = ScanContext.for_current_machine(system)
    source = SoftwareCompressionEstimateSource.load_default()
    return [f for d in win32.fixed_drives() for f in source.other_drive_folders(d, ctx)]


def _games() -> list[steam.SteamGame]:
    root = steam.find_steam_root()
    return steam.load_games(root) if root else []


def _state() -> State:
    return State.load()


def _compress_software(progress: Callable[[str], None], lang: str) -> list[str]:
    """Programs go through the elevated plan (Program Files needs admin)."""
    from datetime import UTC, datetime

    from cryospace import checklist, cli
    from cryospace.clean import executor
    from cryospace.clean.plan import CleanPlan, PlanItem
    from cryospace.display import gb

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
    lines = []
    for r in run.results:
        freed = f" {gb(r.freed_bytes)}" if r.freed_bytes else ""
        line = f"{title.for_lang(lang)}: {checklist.OUTCOME_TEXT[r.outcome].for_lang(lang)}{freed}"
        lines.append(line)
        progress(line)
    return lines


def _compress_game(game: steam.SteamGame, progress: Callable[[str], None], lang: str) -> str:
    from cryospace import cli, win32
    from cryospace.compress import games
    from cryospace.settings import Settings

    progress(f"{game.name}…")
    mode = Settings.load().mode_for(games.game_key(game.app_id))
    result = games.compress_game(game, mode, State.load(), win32.running_exe_paths())
    line = cli.target_line(game.name, result, lang)
    progress(line)
    return line


def _compress_program(folder: Path, progress: Callable[[str], None], lang: str) -> str:
    """One program outside the system's program folders, compressed in this process."""
    from cryospace import cli, win32
    from cryospace.compress import software
    from cryospace.settings import Settings

    progress(f"{folder.name}…")
    mode = Settings.load().mode_for(software.soft_key(folder))
    result = software.compress_program(folder, mode, State.load(), win32.running_exe_paths())
    line = cli.target_line(folder.name, result, lang)
    progress(line)
    return line


def _extra_folders() -> list[Path]:
    from cryospace.settings import Settings

    return [Path(f) for f in Settings.load().extra_folders]


def _taken(but: Path | None = None) -> list[Path]:
    """Every folder already in the compression list (programs, games, added folders)."""
    found = [*_programs(), *(g.install_path for g in _games()), *_extra_folders()]
    return [f for f in found if but is None or f != but]


def _compress_folder(folder: Path, progress: Callable[[str], None], lang: str) -> str:
    from cryospace import cli, win32
    from cryospace.compress import folders
    from cryospace.settings import Settings

    progress(f"{folder}…")
    [result] = folders.compress_folders(
        [folder],
        Settings.load().mode_for,
        State.load(),
        win32.running_exe_paths(),
        lambda f: folders.refusal_here(f, _taken(but=f)),
    )
    line = cli.target_line(str(folder), result, lang)
    progress(line)
    return line


def _compress_all(progress: Callable[[str], None]) -> list[str]:
    """One-click compression: programs, every Steam game (each benchmarked first), then the
    folders the user added. Whatever is on the "do not compress" list is skipped."""
    lang = app_language()
    lines = _compress_software(progress, lang)
    lines += [_compress_program(p, progress, lang) for p in _other_drive_programs()]
    lines += [_compress_game(game, progress, lang) for game in _games()]
    lines += [_compress_folder(folder, progress, lang) for folder in _extra_folders()]
    return lines


def _free(drive: str) -> int:
    return shutil.disk_usage(f"{drive}:\\").free


def _make_room(drive: str, need: int, progress: Callable[[str], None]) -> None:
    """Compress what isn't compressed yet on ``drive`` until ``need`` bytes are free."""
    from cryospace.compress import room
    from cryospace.settings import Settings

    lang = app_language()
    candidates = room.room_candidates(
        drive, Settings.load(), State.load(), _extra_folders(), _games(), _programs()
    )
    software_done = False
    elsewhere = _other_drive_programs()
    for c in candidates:
        if _free(drive) >= need:
            return
        if c.kind == "folder":
            _compress_folder(c.path, progress, lang)
        elif c.kind == "game" and c.game is not None:
            _compress_game(c.game, progress, lang)
        elif c.kind == "software" and c.path in elsewhere:
            _compress_program(c.path, progress, lang)
        elif c.kind == "software" and not software_done:
            _compress_software(progress, lang)  # one admin prompt covers every program
            software_done = True


def _decompress(key: str, progress: Callable[[str], None]) -> TargetResult | None:
    from cryospace.compress import room

    return room.decompress_making_room(key, State.load, _free, _make_room, progress, app_language())


def _check_folder(folder: Path, taken: list[Path]) -> Text | None:
    from cryospace.compress.folders import refusal_here

    return refusal_here(folder, taken)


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
