"""Command line: ``cryospace scan``, ``clean`` and ``undo``."""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import os
import shutil
import subprocess
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from cryospace import __version__, checklist, steam, win32
from cryospace.clean import executor, history
from cryospace.clean.actions import (
    SAGE_ID,
    CommandAction,
    ExecEnv,
    Outcome,
    WindowsOldAction,
    action_for,
)
from cryospace.clean.elevate import run_elevated
from cryospace.clean.executor import RunResult
from cryospace.clean.plan import CleanPlan, PlanItem, build_plan
from cryospace.clean.uninstall import backup_saves, default_backup_root
from cryospace.compress import games, software
from cryospace.compress.software import TargetResult
from cryospace.compress.state import State
from cryospace.display import CATEGORY_NAMES, PERMANENT, gb, size_text
from cryospace.guard import check, emergency, task
from cryospace.guard.emergency import EMERGENCY_BYTES
from cryospace.make_room import choose_drive, plan_room, target_bytes, usable_drives
from cryospace.model import Category, CommandRunner, ProcessCommandRunner, ScanContext, Text
from cryospace.scanner import FALLBACK_GAME_BYTES, Scanner, ScanReport, estimate_capacity
from cryospace.settings import Settings
from cryospace.steam_cloud import CloudStatus, cloud_status
from cryospace.store import fetch_requirement, parse_app_id, parse_size

__all__ = ["gb", "main", "render"]


class UsageError(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # type: ignore[override]
        raise UsageError(message)


def render(report: ScanReport, lang: str) -> str:
    zh = lang == "zh"
    d = report.drive
    lines = [
        f"CryoSpace {__version__} · " + (f"{d.drive} 盘" if zh else f"Drive {d.drive}:"),
        (
            f"总容量 {gb(d.total_bytes)}，剩余 {gb(d.free_bytes)}；"
            f"这块盘上有 {d.steam_game_count} 款 Steam 游戏"
            if zh
            else f"Size {gb(d.total_bytes)}, free {gb(d.free_bytes)}; "
            f"{d.steam_game_count} Steam games on this drive"
        ),
        "",
    ]
    for total in report.totals:
        name = CATEGORY_NAMES[total.category].for_lang(lang)
        more = "+" if total.any_unmeasured else ""
        lines.append(
            f"【{name}】 {gb(total.bytes)}{more}" if zh else f"[{name}] {gb(total.bytes)}{more}"
        )
        for item in (i for i in report.items if i.category is total.category):
            mark = "☑" if item.default_checked else "☐"
            tags = []
            if item.permanent:
                tags.append(PERMANENT.for_lang(lang))
            if item.frees_other_drive(d.drive):
                tags.append(
                    f"[腾出的是 {item.frees_drive} 盘]"
                    if zh
                    else f"[frees drive {item.frees_drive}]"
                )
            tag_text = (" " + " ".join(tags)) if tags else ""
            lines.append(f"  {mark} {item.title.for_lang(lang)}  {size_text(item, lang)}{tag_text}")
            lines.append(f"      {item.explanation.for_lang(lang)}")
            if item.caveat:
                lines.append(f"      ⚠ {item.caveat.for_lang(lang)}")
        lines.append("")

    if report.failures:
        lines.append(
            "⚠ 以下检查出错，结果中缺少这部分：" if zh else "⚠ These checks failed and are missing:"
        )
        lines.extend(f"    {f}" for f in report.failures)
        lines.append("")

    c = report.capacity
    avg = gb(c.average_game_bytes)
    if zh:
        basis = f"按平均 {avg}/款" + ("，参考值" if c.average_is_fallback else "")
        lines.append(
            f"默认勾选可腾出 {gb(c.reclaim_default_bytes)} → "
            f"能多装 {c.more_games_default} 款大作；"
            f"全部可腾出 {gb(c.reclaim_all_bytes)} → 能多装 {c.more_games_all} 款（{basis}）"
        )
        lines.append("（只检测，没有删除或改动任何文件）")
        if not report.was_elevated:
            lines.append("提示：以管理员身份运行可测量更多项目")
    else:
        basis = f"at {avg} per game" + (", a typical size" if c.average_is_fallback else "")
        lines.append(
            f"Default selection frees {gb(c.reclaim_default_bytes)} → room for "
            f"{c.more_games_default} more big games; everything frees {gb(c.reclaim_all_bytes)} → "
            f"{c.more_games_all} more ({basis})"
        )
        lines.append("(Scan only: nothing was deleted or changed.)")
        if not report.was_elevated:
            lines.append("Tip: run as administrator to measure more items.")
    return "\n".join(lines)


def default_drive() -> str:
    root = steam.find_steam_root()
    if root:
        libraries = steam.load_library_paths(root)
        if libraries and (letter := steam.drive_letter(libraries[0])):
            return letter
    return os.environ.get("SYSTEMDRIVE", "C:")[:1].upper()


def default_lang() -> str:
    try:
        import ctypes
        import locale

        lang_id = ctypes.windll.kernel32.GetUserDefaultUILanguage()
        name = locale.windows_locale.get(lang_id, "")
    except (AttributeError, OSError):
        name = ""
    return "zh" if name.lower().startswith("zh") else "en"


def drive_exists(letter: str) -> bool:
    return Path(f"{letter}:\\").exists()


def margin_for_drive(state: State, settings: Settings, drive: str) -> int:
    """Rebound margin (spec §6B) of everything compressed on ``drive``; 0 if switched off."""
    if not settings.rebound_margin:
        return 0
    letter = drive[:1].upper()
    return sum(e.saved for e in state.entries.values() if Path(e.path).drive[:1].upper() == letter)


def software_folders_here() -> list[Path]:
    from cryospace.sources.software import SoftwareCompressionEstimateSource

    ctx = ScanContext.for_current_machine(os.environ.get("SYSTEMDRIVE", "C:")[:1])
    root = str(ctx.steam_root).lower() if ctx.steam_root else None
    return [
        f
        for f in SoftwareCompressionEstimateSource.load_default().program_folders(ctx)
        if str(f).lower() != root
    ]


OUTCOME_WORDS = {
    "compressed": Text("已压缩", "compressed"),
    "decompressed": Text("已解压", "decompressed"),
    "missing": Text("已不存在，记录已删除", "gone; record removed"),
    "skipped_never": Text("设置为不压缩，跳过", "set to never; skipped"),
    "skipped_running": Text("正在运行，跳过", "running; skipped"),
    "skipped_updating": Text("Steam 正在下载或更新，跳过", "Steam is updating it; skipped"),
    "skipped_no_space": Text("空间不够做测速，跳过", "not enough space to benchmark; skipped"),
    "skipped_low_saving": Text(
        "压缩收益太低或会变慢，跳过", "too little saving or would load slower; skipped"
    ),
    "reverted_slow": Text("压缩后变慢，已自动还原", "slower after compressing; reverted"),
    "refused": Text("不能压缩这个位置", "this location can't be compressed"),
    "partial": Text(
        "部分文件没能解压（可能正在使用，或需要管理员权限），记录已保留，可以稍后再试",
        "some files could not be decompressed (in use, or needs admin); kept for a retry",
    ),
    "revert_failed": Text(
        "压缩后变慢，但没能全部还原，记录已保留，可以用 decompress 再试",
        "slower after compressing but the revert failed; kept for `decompress`",
    ),
}


def target_line(name: str, result: TargetResult, lang: str) -> str:
    word = OUTCOME_WORDS.get(result.outcome, Text(result.outcome, result.outcome)).for_lang(lang)
    algo = f" [{result.algo.name}]" if result.algo and result.outcome == "compressed" else ""
    saved = f"，省下 {gb(result.saved)}" if lang == "zh" else f", saved {gb(result.saved)}"
    tail = saved if result.outcome == "compressed" else ""
    return f"{name}: {word}{algo}{tail}"


def _print_target(name: str, result: TargetResult, lang: str) -> None:
    print("  " + target_line(name, result, lang))


def cmd_settings(args: argparse.Namespace, lang: str) -> int:
    zh = lang == "zh"
    s = Settings.load()
    if args.mode:
        s.mode = args.mode
    for raw in args.override or []:
        key, sep, value = raw.partition("=")
        if not sep or value not in ("faster", "smaller", "never", "default"):
            print(f"cryospace: bad override: {raw}", file=sys.stderr)
            return 1
        if value == "default":
            s.overrides.pop(key, None)
        else:
            s.overrides[key] = value
    if args.rebound_margin:
        s.rebound_margin = args.rebound_margin == "on"
    if (args.mode or args.override or args.rebound_margin) and not s.save():
        print(
            "cryospace: 设置保存失败" if zh else "cryospace: could not save settings",
            file=sys.stderr,
        )
        return 1
    print(
        ("压缩模式：" if zh else "Mode: ")
        + ("更快" if s.mode == "faster" and zh else "更小" if zh else s.mode)
    )
    print(
        ("更新反弹余量：" if zh else "Rebound margin: ")
        + ("开" if s.rebound_margin and zh else "关" if zh else "on" if s.rebound_margin else "off")
    )
    for key, value in s.overrides.items():
        print(f"  {key} = {value}")
    return 0


def cmd_status(lang: str) -> int:
    zh = lang == "zh"
    state, settings = State.load(), Settings.load()
    if not state.entries:
        print("还没有压缩过任何东西。" if zh else "Nothing has been compressed yet.")
    for e in state.entries.values():
        print(f"  {e.key}  {e.algo}  {gb(e.original_bytes)} → {gb(e.compressed_bytes)}  {e.path}")
    margin = state.rebound_margin()
    if zh:
        state_text = "开" if settings.rebound_margin else "关（不预留）"
        print(f"更新反弹余量：{gb(margin)}（{state_text}）")
    else:
        state_text = "on" if settings.rebound_margin else "off (not reserved)"
        print(f"Rebound margin: {gb(margin)} ({state_text})")
    for line in protection_status_lines(lang):
        print(line)
    return 0


def cmd_decompress(args: argparse.Namespace, lang: str) -> int:
    state = State.load()
    keys = list(state.entries) if args.all else [args.key] if args.key else []
    if not keys:
        print("cryospace: give a key (see `cryospace status`) or --all", file=sys.stderr)
        return 1
    code = 0
    for key in keys:
        result = software.decompress_target(key, state)
        if result is None:
            print(f"cryospace: unknown key {key}", file=sys.stderr)
            code = 1
            continue
        _print_target(key, result, lang)
        if result.outcome == "partial":
            code = 2
    return code


def cmd_compress(args: argparse.Namespace, lang: str) -> int:
    zh = lang == "zh"
    settings = Settings.load()
    if args.mode and args.mode != settings.mode:
        settings.mode = args.mode
        settings.save()
        print(("已把压缩模式改为：" if zh else "Mode set to: ") + args.mode)
    if args.software:
        folders = software_folders_here()
        if args.dry_run:
            print("演练模式，不会改动任何东西：" if zh else "Dry run, nothing will be changed:")
            for f in folders:
                print(f"  {f}  ({settings.mode_for(software.soft_key(f))})")
            return 0
        root = steam.find_steam_root()
        plan = CleanPlan(
            os.environ.get("SYSTEMDRIVE", "C:")[:1].upper(),
            [
                PlanItem(
                    "compress-software",
                    Text("压缩已安装的软件", "Compress installed software"),
                    (),
                    0,
                    False,
                )
            ],
            datetime.now(UTC),
            str(root) if root else None,
            str(_profile()) if _profile() else None,
        )
        env = env_for_plan(plan, is_admin())
        print("正在压缩软件，可能需要几分钟……" if zh else "Compressing programs…", flush=True)
        run = executor.run_plan(plan, env, launcher)
        titles = {"compress-software": plan.items[0].title}
        print(checklist.render_result(run, titles, FALLBACK_GAME_BYTES, lang))
        return 2 if any(r.outcome is Outcome.FAILED for r in run.results) else 0
    root = steam.find_steam_root()
    all_games = steam.load_games(root) if root else []
    if args.game is not None:
        targets = [g for g in all_games if g.app_id == args.game]
        if not targets:
            print(f"cryospace: game {args.game} is not installed", file=sys.stderr)
            return 1
    else:
        targets = all_games
    if args.dry_run:
        for g in targets:
            print(f"  {g.name}  {g.install_path}  ({settings.mode_for(games.game_key(g.app_id))})")
        return 0
    state = State.load()
    running = win32.running_exe_paths()
    for g in targets:
        print(
            f"正在测速并压缩《{g.name}》……" if zh else f"Benchmarking and compressing {g.name}…",
            flush=True,
        )
        result = games.compress_game(g, settings.mode_for(games.game_key(g.app_id)), state, running)
        _print_target(g.name, result, lang)
    return 0


def system_free() -> int:
    return shutil.disk_usage(f"{os.environ.get('SYSTEMDRIVE', 'C:')[:1]}:\\").free


def real_guard_env() -> check.GuardEnv:
    """The real environment for the daily check (user-level, no admin)."""
    from cryospace.sizer import measure

    state, settings = State.load(), Settings.load()
    local_programs = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Programs"
    folders = software_folders_here()
    prefix = os.path.normcase(str(local_programs)).rstrip("\\") + os.sep
    user = [f for f in folders if os.path.normcase(str(f)).startswith(prefix)]
    admin = [f for f in folders if f not in user]
    running = win32.running_exe_paths()
    command = task.guard_command()

    def compress(folder: Path) -> int:
        mode = settings.mode_for(software.soft_key(folder))
        return software.compress_program(folder, mode, state, running).saved

    return check.GuardEnv(
        free=system_free,
        state=state,
        settings=settings,
        user_programs=lambda: user,
        admin_programs=lambda: admin,
        compress=compress,
        set_hourly=lambda on: _set_hourly(command, on),
        notify=check.toast,
        ensure_emergency=lambda free: emergency.ensure_emergency_file(free=free),
        current_size=lambda p: measure(Path(p)).bytes,
    )


def _set_hourly(command: str, on: bool) -> None:
    """The hourly check is only switched ON while the daily check is installed: after
    `protect off` nothing (not even emergency mode) turns checks back on."""
    if on and not task.installed()[task.DAILY]:
        return
    task.set_hourly(command, on)


def offer_protection(lang: str) -> None:
    """Ask once whether to turn on the daily check (a scheduled task is a change to the
    user's system, so it is never created without asking)."""
    zh = lang == "zh"
    settings = Settings.load()
    if settings.protect_asked:
        return
    answer = input(
        "要开启每天自动检查空间吗？空间快满时会自动压缩你自己文件夹里不常用的软件，从不删除东西。"
        "输入 y 开启，回车跳过："
        if zh
        else "Turn on a daily space check? When space runs low it compresses rarely used "
        "programs in your own folders; it never deletes anything. y = on: "
    )
    settings.protect_asked = True
    settings.save()
    if answer.strip().lower() in ("y", "yes"):
        ok = task.install_daily(task.guard_command())
        print(
            ("每天检查已开启。" if ok else "开启失败。")
            if zh
            else ("Daily check is on." if ok else "Could not turn it on.")
        )


def prepare_protection(lang: str) -> None:
    """spec §6B: the 1 GB emergency space is always on; offer the daily check once."""
    emergency.ensure_emergency_file(free=system_free())
    if not task.installed()[task.DAILY]:
        offer_protection(lang)


def cmd_guard() -> int:
    """Hidden: run by the scheduled task. Silent; never raises."""
    try:
        check.run_guard(real_guard_env())
    except Exception:  # a background check must never crash with a dialog
        return 1
    return 0


def protection_status_lines(lang: str) -> list[str]:
    zh = lang == "zh"
    tasks = task.installed()
    has_space = emergency.exists()
    if zh:
        return [
            "每天检查：" + ("已开启" if tasks[task.DAILY] else "未开启（cryospace protect on）"),
            "空间紧张时每小时检查：" + ("正在进行" if tasks[task.HOURLY] else "未进行"),
            "救急空间（1G）："
            + (
                "已就位"
                if has_space
                else "未建立（运行 cryospace protect on 建立；剩余空间不足时不会建立）"
            ),
        ]
    return [
        "Daily check: " + ("on" if tasks[task.DAILY] else "off (cryospace protect on)"),
        "Hourly check while space is low: " + ("running" if tasks[task.HOURLY] else "not running"),
        "Emergency space (1 GB): "
        + ("in place" if has_space else "not created (run cryospace protect on; needs free room)"),
    ]


def cmd_protect(action: str, lang: str) -> int:
    zh = lang == "zh"
    if action == "on":
        made = emergency.ensure_emergency_file()
        ok = task.install_daily(task.guard_command())
        print(
            ("每天检查已开启。" if ok else "开启每天检查失败。")
            if zh
            else ("Daily check is on." if ok else "Could not create the daily check.")
        )
        if made:
            print("1G 救急空间已就位。" if zh else "1 GB emergency space is in place.")
        return 0 if ok else 2
    if action == "off":
        task.uninstall()
        print(
            "每天检查已关闭。1G 救急空间会保留（这一项不能关闭）。"
            if zh
            else "Daily check is off. The 1 GB emergency space stays (it can't be switched off)."
        )
        return 0
    for line in protection_status_lines(lang):
        print(line)
    return 0


def cmd_emergency(lang: str) -> int:
    """spec §6B emergency mode. Must work even when nothing can be written."""
    zh = lang == "zh"
    print("紧急释放空间" if zh else "Emergency: free up space")
    freed = emergency.release_emergency_file()
    if freed:
        print(
            f"① 已释放救急空间 {gb(freed)}" if zh else f"1. Released emergency space: {gb(freed)}"
        )
    drive = os.environ.get("SYSTEMDRIVE", "C:")[:1].upper()
    ctx, report = _scan(drive, False, lang)
    safe = [
        i.id
        for i in report.items
        if i.category is Category.SAFE_DELETE and checklist.is_available(i)
    ]
    if safe:
        print("② 清理放心删的缓存：" if zh else "2. Clear safe-to-delete caches:")
        run = clean_selected(report, ctx, safe, lang, require_y=True)
        if run is not None:
            print(checklist.render_result(run, _titles(report), FALLBACK_GAME_BYTES, lang))
    print("③ 压缩不常用的软件……" if zh else "3. Compressing rarely used programs…", flush=True)
    try:
        check.run_guard(real_guard_env())
    except Exception as exc:  # keep going: the remaining steps may still help
        print(f"   压缩出错：{exc!r}" if zh else f"   compression failed: {exc!r}")
    if system_free() < emergency.CREATE_ONLY_ABOVE:
        print(
            "④ 还是不够。下面这些需要你自己决定（系统项目和久未游玩的游戏）："
            if zh
            else "4. Still not enough. Decide on these (system items, idle games):"
        )
        selected = checklist.select(report, lang, input, print, preselect=[])
        if selected:
            run = clean_selected(report, ctx, selected, lang, require_y=True)
            if run is not None:
                print(checklist.render_result(run, _titles(report), FALLBACK_GAME_BYTES, lang))
    if emergency.ensure_emergency_file(free=system_free()):
        print("⑤ 已重新建立 1G 救急空间。" if zh else "5. Emergency space re-created.")
    print(
        f"现在 {drive} 盘剩余 {gb(system_free())}。"
        if zh
        else f"Free on {drive}: now {gb(system_free())}."
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="cryospace", description="Fit more Steam games on a small SSD.")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True, parser_class=_Parser)
    scan = sub.add_parser("scan", help="show how much space can be freed (changes nothing)")
    scan.add_argument("--drive", help="drive letter to scan, e.g. C (default: Steam's drive)")
    scan.add_argument("--lang", choices=["zh", "en"], help="output language")
    scan.add_argument("--deep", action="store_true", help="also measure slow items (WinSxS)")
    scan.add_argument("--json", metavar="FILE", help="also write the full report as JSON")
    clean = sub.add_parser("clean", help="free the chosen items")
    clean.add_argument("--drive", help="drive letter, e.g. C (default: Steam's drive)")
    clean.add_argument("--lang", choices=["zh", "en"], help="output language")
    chosen = clean.add_mutually_exclusive_group()
    chosen.add_argument("--items", help="comma-separated item ids (see scan --json)")
    chosen.add_argument("--defaults", action="store_true", help="the pre-ticked items")
    clean.add_argument("--dry-run", action="store_true", help="show what would be done")
    clean.add_argument("--yes", action="store_true", help="confirm items that can't be undone")
    room = sub.add_parser("make-room", help="make room to install a Steam game")
    room.add_argument("game", nargs="?", help="store link, app id, or size such as 130G")
    room.add_argument(
        "--drive",
        help="drive to make room on (default: the Steam library drive with the most free space)",
    )
    room.add_argument("--lang", choices=["zh", "en"], help="output language")
    comp = sub.add_parser("compress", help="transparently compress programs or Steam games")
    what = comp.add_mutually_exclusive_group(required=True)
    what.add_argument("--software", action="store_true", help="installed programs")
    what.add_argument("--game", type=int, metavar="APPID", help="one Steam game")
    what.add_argument("--games", action="store_true", help="every installed Steam game")
    comp.add_argument("--mode", choices=["faster", "smaller"], help="also saved as the default")
    comp.add_argument("--dry-run", action="store_true", help="list what would be compressed")
    comp.add_argument("--lang", choices=["zh", "en"], help="output language")
    dec = sub.add_parser("decompress", help="undo compression")
    dec.add_argument("key", nargs="?", help="a key from `cryospace status`")
    dec.add_argument("--all", action="store_true", help="everything CryoSpace compressed")
    dec.add_argument("--lang", choices=["zh", "en"], help="output language")
    stat = sub.add_parser("status", help="what is compressed, and full-disk protection")
    stat.add_argument("--lang", choices=["zh", "en"], help="output language")
    sett = sub.add_parser("settings", help="show or change settings")
    sett.add_argument("--mode", choices=["faster", "smaller"], help="compression mode")
    sett.add_argument("--override", action="append", metavar="KEY=faster|smaller|never|default")
    sett.add_argument("--rebound-margin", choices=["on", "off"], dest="rebound_margin")
    sett.add_argument("--lang", choices=["zh", "en"], help="output language")
    prot = sub.add_parser("protect", help="daily full-disk check (user level)")
    prot.add_argument("action", choices=["on", "off", "status"])
    prot.add_argument("--lang", choices=["zh", "en"], help="output language")
    emer = sub.add_parser("emergency", help="the disk is full: free space step by step")
    emer.add_argument("--lang", choices=["zh", "en"], help="output language")
    undo = sub.add_parser("undo", help="undo a reversible change (hibernation, CompactOS)")
    undo.add_argument("--lang", choices=["zh", "en"], help="output language")
    return parser


def report_dir() -> Path:
    """Folder for saved reports: next to the .exe when packaged, else the current folder."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path.cwd()


def history_path() -> Path:
    return history.default_path()


def undo_runner() -> CommandRunner:
    return ProcessCommandRunner()


# Indirections so tests can replace the real UAC prompt and machine environment.
launcher = run_elevated
env_for_plan = executor.env_for_plan
is_admin = win32.is_admin


def _setup_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and not stream.isatty():
            stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]


def interactive() -> bool:
    return sys.stdin is not None and sys.stdin.isatty()


NO_CONSOLE = Text(
    "cryospace: 卸载游戏要在 Steam 里确认，需要在交互窗口中运行",
    "cryospace: uninstalling needs an interactive console (you confirm in Steam)",
)


def _profile() -> Path | None:
    raw = os.environ.get("USERPROFILE")
    return Path(raw) if raw else None


def _titles(report: ScanReport) -> dict[str, Text]:
    return {i.id: i.title for i in report.items}


def _run_clean(plan: CleanPlan, report: ScanReport, ctx: ScanContext, lang: str) -> RunResult:
    env = env_for_plan(plan, ctx.is_elevated)
    print("正在清理，请稍候……" if lang == "zh" else "Cleaning, please wait…", flush=True)
    run = executor.run_plan(plan, env, launcher)
    # Disk full or data folder unwritable: the clean itself still counts.
    with contextlib.suppress(OSError):
        history.record(run.results, _titles(report), history_path())
    return run


def describe(item: PlanItem, env: ExecEnv) -> list[str]:
    """What cleaning ``item`` would do, for --dry-run."""
    action = action_for(item.id)
    if isinstance(action, WindowsOldAction):
        return [f"cleanmgr /sagerun:{SAGE_ID}"]
    if isinstance(action, CommandAction):
        return [subprocess.list2cmdline(list(action.argv(env)))]
    age = f" (>{item.min_age_hours} h)" if item.min_age_hours else ""
    return [f"{p}{age}" for p in item.paths]


def _scan(drive: str, deep: bool, lang: str) -> tuple[ScanContext, ScanReport]:
    print("正在扫描……" if lang == "zh" else "Scanning…", file=sys.stderr, flush=True)
    ctx = ScanContext.for_current_machine(drive)
    return ctx, with_reserve(Scanner.create_default(deep).run(ctx), drive)


def with_reserve(report: ScanReport, drive: str) -> ScanReport:
    """Recompute "how many more games" keeping the rebound margin free (spec §6B)."""
    reserved = margin_for_drive(State.load(), Settings.load(), drive)
    if not reserved:
        return report
    capacity = estimate_capacity(report.drive, report.items, reserved)
    return dataclasses.replace(report, capacity=capacity)


def cmd_clean(args: argparse.Namespace, drive: str, lang: str) -> int:
    zh = lang == "zh"
    if not args.items and not args.defaults:
        print("cryospace: give --items or --defaults", file=sys.stderr)
        return 1
    ctx, report = _scan(drive, False, lang)
    if args.defaults:
        selected = checklist.default_ids(report)
    else:
        selected = [i.strip() for i in args.items.split(",") if i.strip()]
    try:
        plan = build_plan(report, selected, ctx.steam_root, _profile())
    except ValueError as exc:
        print(f"cryospace: {exc}", file=sys.stderr)
        return 1
    if args.dry_run:
        env = env_for_plan(plan, ctx.is_elevated)
        print("演练模式，不会改动任何东西：" if zh else "Dry run, nothing will be changed:")
        for item in plan.items:
            flag = PERMANENT.for_lang(lang) if item.permanent else ""
            print(f"  {item.title.for_lang(lang)} {flag}".rstrip())
            for line in describe(item, env):
                print(f"      {line}")
        return 0
    if any(i.permanent for i in plan.items) and not args.yes:
        print(
            "cryospace: 包含永久项目，请加 --yes 确认"
            if zh
            else "cryospace: includes items that cannot be undone; add --yes to confirm",
            file=sys.stderr,
        )
        return 1
    if any(i.id.startswith("uninstall-") for i in plan.items) and not interactive():
        print(NO_CONSOLE.for_lang(lang), file=sys.stderr)
        return 1
    by_id = {i.id: i for i in report.items}
    backups = checklist.uninstall_safety(
        [by_id[i.id] for i in plan.items],
        _cloud_statuses(report, ctx.steam_root),
        lang,
        input,
        print,
    )
    if backups is None:
        return 1
    failed = _backup(report, ctx, backups, lang)
    if failed:
        plan = build_plan(
            report, [i.id for i in plan.items if i.id not in failed], ctx.steam_root, _profile()
        )
    run = _run_clean(plan, report, ctx, lang)
    print(checklist.render_result(run, _titles(report), report.capacity.average_game_bytes, lang))
    return 2 if any(r.outcome is Outcome.FAILED for r in run.results) else 0


def cmd_undo(lang: str) -> int:
    zh = lang == "zh"
    entries = history.undoable(history_path())
    if not entries:
        print("没有可以撤销的操作。" if zh else "Nothing to undo.")
        return 0
    for n, e in enumerate(entries, 1):
        when = e.time.astimezone().strftime("%Y-%m-%d %H:%M")
        print(f"  {n}  {e.title.for_lang(lang)}  ({when})")
    answer = input("输入要撤销的编号，回车取消：" if zh else "Number to undo, Enter to cancel: ")
    answer = answer.strip()
    if not answer.isdigit() or not 1 <= int(answer) <= len(entries):
        return 0
    entry = entries[int(answer) - 1]
    outcome = history.undo(entry, undo_runner(), is_admin(), launcher, history_path())
    print(f"{entry.title.for_lang(lang)}: {checklist.OUTCOME_TEXT[outcome].for_lang(lang)}")
    return 0 if outcome is Outcome.DONE else 2


def cmd_execute_plan(plan_file: str, result_file: str, digest: str) -> int:
    """Hidden: run by the elevated copy of CryoSpace. Refuses a plan whose bytes don't
    match the digest given on the (tamper-proof) UAC command line."""
    data = Path(plan_file).read_bytes()
    if executor.plan_digest(data) != digest:
        print("cryospace: plan file was changed; refusing to run", file=sys.stderr)
        return 3
    plan = CleanPlan.from_json(data.decode("utf-8"))
    results = executor.execute_elevated_part(plan, env_for_plan(plan, True))
    Path(result_file).write_text(executor.results_to_json(results), encoding="utf-8")
    return 0


def cmd_run_undo(item_id: str, history_file: str) -> int:
    """Hidden: run by the elevated copy of CryoSpace."""
    path = Path(history_file)
    for entry in history.undoable(path):
        if entry.item_id == item_id:
            outcome = history.undo(entry, undo_runner(), True, launcher, path)
            return 0 if outcome is Outcome.DONE else 1
    return 1


def _save(path: Path, text: str, lang: str) -> None:
    try:
        path.write_text(text, encoding="utf-8")
    except OSError as exc:
        print(f"保存失败：{exc}" if lang == "zh" else f"Could not save {path.name}: {exc}")


def _cloud_statuses(report: ScanReport, steam_root: Path | None) -> dict[str, CloudStatus]:
    out: dict[str, CloudStatus] = {}
    for item in report.items:
        if item.category is Category.UNINSTALL and steam_root is not None:
            app_id = int(item.id.removeprefix("uninstall-"))
            out[item.id] = cloud_status(steam_root, app_id)[0]
    return out


def _backup(report: ScanReport, ctx: ScanContext, ids: Sequence[str], lang: str) -> set[str]:
    """Copy saves for ``ids``. Returns the ids whose backup FAILED: those games must not be
    uninstalled, because the user asked for a backup first."""
    if ctx.steam_root is None:
        return set(ids)
    zh = lang == "zh"
    failed: set[str] = set()
    titles = _titles(report)
    for item_id in ids:
        app_id = int(item_id.removeprefix("uninstall-"))
        name = titles[item_id].for_lang(lang)
        try:
            dest = backup_saves(ctx.steam_root, app_id, name, default_backup_root())
        except OSError as exc:
            failed.add(item_id)
            print(
                f"备份《{name}》失败（{exc}），这款游戏这次不卸载。"
                if zh
                else f"Backup of {name} failed ({exc}); it will not be uninstalled."
            )
            continue
        if dest is not None:
            print(f"已备份《{name}》的存档到：{dest}" if zh else f"Saved {name} to: {dest}")
    return failed


def clean_selected(
    report: ScanReport,
    ctx: ScanContext,
    selected: Sequence[str],
    lang: str,
    *,
    require_y: bool,
) -> RunResult | None:
    """Safety checks, confirmation, backups, then the clean. ``None`` if cancelled."""
    by_id = {i.id: i for i in report.items}
    chosen = [by_id[i] for i in selected]
    backups = checklist.uninstall_safety(
        chosen, _cloud_statuses(report, ctx.steam_root), lang, input, print
    )
    if backups is None:
        print("已取消。" if lang == "zh" else "Cancelled.")
        return None
    if not checklist.confirm(chosen, lang, input, print, require_y=require_y):
        return None
    failed = _backup(report, ctx, backups, lang)
    remaining = [i for i in selected if i not in failed]
    if not remaining:
        return None
    plan = build_plan(report, remaining, ctx.steam_root, _profile())
    return _run_clean(plan, report, ctx, lang)


def _ask_requirement(game: str | None, lang: str) -> tuple[str, int] | None:
    """``(name, bytes)`` from a size like 130G, a store link or an app id."""
    zh = lang == "zh"
    text = game
    sizes_only = False  # after a failed store lookup, "130" means 130 GB
    while True:
        if text is None or not text.strip():
            text = input(
                "输入 Steam 商店链接、游戏编号，或需要的大小（例如 130G），直接回车退出："
                if zh
                else "Steam store link, app id, or size (e.g. 130G); Enter to quit: "
            )
            if not text.strip():
                return None
        if sizes_only and text.strip().isdigit():
            text = text.strip() + "G"
        size = parse_size(text)
        if size is not None:
            return (text.strip(), size)
        app_id = None if sizes_only else parse_app_id(text)
        if app_id is not None:
            print("正在查询 Steam 商店……" if zh else "Asking the Steam store…", flush=True)
            info = fetch_requirement(app_id)
            if info is not None:
                return (info.name_zh if zh else info.name_en, info.bytes)
            print(
                "查不到这款游戏需要多大空间，请直接输入大小，例如 130G。"
                if zh
                else "Could not get the size from Steam; type it, e.g. 130G."
            )
            sizes_only = True
        else:
            print("没看懂，请输入链接、编号或大小。" if zh else "Not understood.")
        text = None


def make_room_flow(
    game: str | None, drive: str | None, lang: str
) -> tuple[RunResult, ScanReport] | None:
    """Returns the run and the report it was planned from (for titles), or ``None``."""
    zh = lang == "zh"
    wanted = _ask_requirement(game, lang)
    if wanted is None:
        return None
    name, required = wanted
    root = steam.find_steam_root()
    if drive is None:
        libraries = steam.load_library_paths(root) if root else []
        free = usable_drives(libraries, lambda d: shutil.disk_usage(f"{d}:\\").free)
        drive = choose_drive(
            libraries,
            lambda d: free.get(d, 0),
            os.environ.get("SYSTEMDRIVE", "C:")[:1].upper(),
        )
        if len(free) > 1:
            options = "、".join(f"{d}（剩 {gb(f)}）" for d, f in free.items())
            answer = (
                input(
                    f"要在哪个盘腾地方？可选 {options}，回车 = {drive}："
                    if zh
                    else f"Which drive? {', '.join(free)} (Enter = {drive}): "
                )
                .strip()
                .rstrip(":")
                .upper()
            )
            if answer in free:
                drive = answer
    ctx, report = _scan(drive, False, lang)
    target = target_bytes(required)
    room = plan_room(report, target)
    if zh:
        print(
            f"《{name}》需要 {gb(required)}，留 10% 余量按 {gb(target)} 算；"
            f"{drive} 盘剩余 {gb(room.free)}。"
        )
    else:
        print(
            f"{name} needs {gb(required)}; with 10% headroom {gb(target)}. "
            f"Free on {drive}: {gb(room.free)}."
        )
    if room.gap == 0:
        print("现在就装得下，不用清理。" if zh else "It already fits; nothing to clean.")
        return None
    print(f"还差 {gb(room.gap)}。" if zh else f"{gb(room.gap)} missing.")
    if not room.enough:
        print(
            f"就算全部清理也只能腾出 {gb(room.covered)}，还是不够。"
            if zh
            else f"Even everything frees only {gb(room.covered)}; not enough."
        )
    if room.recommended:
        titles = _titles(report)
        names = "、".join(titles[i].for_lang(lang) for i in room.recommended)
        print(
            f"只靠已勾选的还不够，还需要你自己决定要不要勾这些（都是永久的）：{names}"
            if zh
            else f"Ticked items aren't enough; you may also tick (all permanent): {names}"
        )
    selected = checklist.select(
        report, lang, input, print, preselect=room.suggested, need_bytes=room.gap
    )
    if not selected:
        return None
    run = clean_selected(report, ctx, selected, lang, require_y=True)
    if run is None:
        return None
    print()
    print(checklist.render_result(run, _titles(report), report.capacity.average_game_bytes, lang))
    after = run.free_after.get(drive, room.free)
    if after >= target:
        print(f"现在可以安装《{name}》了。" if zh else f"You can install {name} now.")
    else:
        print(f"还差 {gb(target - after)}。" if zh else f"{gb(target - after)} still missing.")
    return run, report


def compress_everything(lang: str) -> None:
    """Double-click option 3: programs, then Steam games, after an explicit y."""
    zh = lang == "zh"
    print(
        "将用 Windows 自带的透明压缩处理已安装的软件和 Steam 游戏：文件内容不变，打开方式不变，"
        "游戏会先在这台电脑上测速，保证加载不会明显变慢；随时可以用 decompress 撤销。"
        if zh
        else "Programs and Steam games will be compressed with Windows' built-in transparent "
        "compression: content unchanged, games benchmarked first so loading stays fast; "
        "undo any time with decompress."
    )
    answer = input("输入 y 开始，其他任意键取消：" if zh else "Type y to start: ")
    if answer.strip().lower() not in ("y", "yes"):
        return
    base = {"mode": None, "dry_run": False, "lang": lang}
    cmd_compress(argparse.Namespace(software=True, game=None, games=False, **base), lang)
    cmd_compress(argparse.Namespace(software=False, game=None, games=True, **base), lang)


def double_click() -> int:
    """No arguments (e.g. the .exe was double-clicked): scan the system drive, save the
    report next to the program, offer the two flows, and keep the window open."""
    lang = default_lang()
    zh = lang == "zh"
    _setup_streams()
    code = 0
    try:
        drive = os.environ.get("SYSTEMDRIVE", "C:")[:1].upper()
        if system_free() < EMERGENCY_BYTES:
            answer = input(
                f"{drive} 盘几乎满了（只剩 {gb(system_free())}），要先紧急释放空间吗？输入 y 进入："
                if zh
                else f"Drive {drive}: is almost full ({gb(system_free())} left). "
                "Free space now? y = yes: "
            )
            if answer.strip().lower() in ("y", "yes"):
                cmd_emergency(lang)
                print()
                input("按回车键退出……" if zh else "Press Enter to exit…")
                return 0
        prepare_protection(lang)
        print("正在扫描，请稍候……" if zh else "Scanning, please wait…", flush=True)
        ctx = ScanContext.for_current_machine(drive)
        report = Scanner.create_default(False).run(ctx)
        text = render(report, lang)
        print(text)
        stamp = report.scanned_at.astimezone().strftime("%Y%m%d-%H%M%S")
        folder = report_dir()
        _save(folder / f"CryoSpace-{stamp}.txt", text, lang)
        _save(folder / f"CryoSpace-{stamp}.json", report.to_json(), lang)
        print()
        while True:
            choice = (
                input(
                    "请选择：1 = 一键瘦身（回车），2 = 装新游戏，帮我腾地方，"
                    "3 = 压缩软件和游戏，q = 退出："
                    if zh
                    else "Choose: 1 = free up space (Enter), 2 = make room for a new game, "
                    "3 = compress programs and games, q = quit: "
                )
                .strip()
                .lower()
            )
            if choice in ("", "1", "2", "3", "q"):
                break
            print("请输入 1、2、3 或 q。" if zh else "Please type 1, 2, 3 or q.")
        run: RunResult | None = None
        result_report = report
        if choice in ("", "1"):
            selected = checklist.select(report, lang, input, print)
            if selected:
                run = clean_selected(report, ctx, selected, lang, require_y=True)
                if run is not None:
                    print()
                    print(
                        checklist.render_result(
                            run, _titles(report), report.capacity.average_game_bytes, lang
                        )
                    )
        elif choice == "3":
            compress_everything(lang)
        elif choice == "2":
            outcome = make_room_flow(None, None, lang)
            if outcome is not None:
                run, result_report = outcome
        if run is not None:
            result = checklist.render_result(
                run,
                _titles(result_report),
                result_report.capacity.average_game_bytes,
                lang,
            )
            _save(folder / f"CryoSpace-{stamp}-结果.txt", result, lang)
        print()
        print(f"结果已保存到：{folder}" if zh else f"Reports saved to: {folder}")
    except Exception as exc:  # show the error instead of a window that vanishes
        print(f"出错了：{exc!r}" if zh else f"Something went wrong: {exc!r}")
        code = 1
    print()
    input("按回车键退出……" if zh else "Press Enter to exit…")
    return code


def main(argv: Sequence[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if not argv:
        return double_click()
    _setup_streams()
    if argv[0] == "_guard":
        return cmd_guard()
    if argv[0] == "_execute-plan":
        return cmd_execute_plan(*argv[1:4]) if len(argv) == 4 else 1
    if argv[0] == "_run-undo" and len(argv) == 3:
        return cmd_run_undo(argv[1], argv[2])
    try:
        args = build_parser().parse_args(argv)
        drive = ""
        if args.command in ("scan", "clean"):
            drive = (args.drive or default_drive()).rstrip(":\\/").upper()
            if len(drive) != 1 or not drive.isalpha() or not drive_exists(drive):
                raise UsageError(f"drive not found: {args.drive}")
    except UsageError as exc:
        print(f"cryospace: {exc}", file=sys.stderr)
        return 1

    lang = args.lang or default_lang()
    try:
        return _dispatch(args, drive, lang)
    except EOFError:
        print(
            "cryospace: 需要输入，但没有可用的输入"
            if lang == "zh"
            else "cryospace: input was needed but none is available",
            file=sys.stderr,
        )
        return 1


def _dispatch(args: argparse.Namespace, drive: str, lang: str) -> int:
    if args.command == "protect":
        return cmd_protect(args.action, lang)
    if args.command == "emergency":
        return cmd_emergency(lang)
    if args.command == "compress":
        return cmd_compress(args, lang)
    if args.command == "decompress":
        return cmd_decompress(args, lang)
    if args.command == "status":
        return cmd_status(lang)
    if args.command == "settings":
        return cmd_settings(args, lang)
    if args.command == "clean":
        return cmd_clean(args, drive, lang)
    if args.command == "undo":
        return cmd_undo(lang)
    if args.command == "make-room":
        room_drive = args.drive.rstrip(":\\/").upper() if args.drive else None
        if room_drive is not None and (len(room_drive) != 1 or not drive_exists(room_drive)):
            print(f"cryospace: drive not found: {args.drive}", file=sys.stderr)
            return 1
        outcome = make_room_flow(args.game, room_drive, lang)
        failed = outcome and any(r.outcome is Outcome.FAILED for r in outcome[0].results)
        return 2 if failed else 0
    _, report = _scan(drive, args.deep, lang)
    print(render(report, lang))
    if args.json:
        try:
            Path(args.json).write_text(report.to_json(), encoding="utf-8")
        except OSError as exc:
            print(f"cryospace: cannot write {args.json}: {exc.strerror}", file=sys.stderr)
            return 1
    return 0
