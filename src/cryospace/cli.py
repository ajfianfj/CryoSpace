"""Command line: ``cryospace scan`` (read-only)."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from cryospace import __version__, steam
from cryospace.model import Category, ScanContext, ScanItem, Status, Text
from cryospace.scanner import Scanner, ScanReport

CATEGORY_NAMES = {
    Category.SAFE_DELETE: Text("放心删", "Safe to delete"),
    Category.SHADER_CACHE: Text("着色器缓存", "Shader caches"),
    Category.SYSTEM: Text("系统级", "System"),
    Category.GAME_CONTENT: Text("游戏内容", "Game content"),
    Category.UNINSTALL: Text("可以卸载的游戏", "Games you could uninstall"),
    Category.COMPRESSION: Text("透明压缩", "Transparent compression"),
}

STATUS_TEXT = {
    Status.NEEDS_ADMIN: Text("需要管理员权限", "needs admin"),
    Status.NOT_MEASURED: Text("未测量", "not measured"),
}

ESTIMATE = Text("估算", "estimate")
PERMANENT = Text("[永久]", "[permanent]")


class UsageError(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # type: ignore[override]
        raise UsageError(message)


def gb(n: int) -> str:
    """Decimal gigabytes, as Steam and drive labels show them; small sizes in MB."""
    if 0 < n < 100_000_000:
        return f"{max(1, round(n / 1_000_000))} MB"
    return f"{n / 1_000_000_000:.1f} G"


def _t(text: Text, lang: str) -> str:
    return text.for_lang(lang)


def _size_text(item: ScanItem, lang: str) -> str:
    if item.bytes is None:
        return STATUS_TEXT.get(item.status, STATUS_TEXT[Status.NOT_MEASURED]).for_lang(lang)
    size = gb(item.bytes)
    if item.status is Status.ESTIMATED:
        size += f"（{_t(ESTIMATE, lang)}）" if lang == "zh" else f" ({_t(ESTIMATE, lang)})"
    elif item.status is Status.PARTIAL:
        size += "+"
    return size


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
        name = _t(CATEGORY_NAMES[total.category], lang)
        more = "+" if total.any_unmeasured else ""
        lines.append(
            f"【{name}】 {gb(total.bytes)}{more}" if zh else f"[{name}] {gb(total.bytes)}{more}"
        )
        for item in (i for i in report.items if i.category is total.category):
            mark = "☑" if item.default_checked else "☐"
            tags = []
            if item.permanent:
                tags.append(_t(PERMANENT, lang))
            if item.frees_other_drive(d.drive):
                tags.append(
                    f"[腾出的是 {item.frees_drive} 盘]"
                    if zh
                    else f"[frees drive {item.frees_drive}]"
                )
            tag_text = (" " + " ".join(tags)) if tags else ""
            lines.append(f"  {mark} {_t(item.title, lang)}  {_size_text(item, lang)}{tag_text}")
            lines.append(f"      {_t(item.explanation, lang)}")
            if item.caveat:
                lines.append(f"      ⚠ {_t(item.caveat, lang)}")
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
            f"还能再装 {c.more_games_default} 款大作；"
            f"全部可腾出 {gb(c.reclaim_all_bytes)} → 还能再装 {c.more_games_all} 款（{basis}）"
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


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="cryospace", description="Fit more Steam games on a small SSD.")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True, parser_class=_Parser)
    scan = sub.add_parser("scan", help="show how much space can be freed (changes nothing)")
    scan.add_argument("--drive", help="drive letter to scan, e.g. C (default: Steam's drive)")
    scan.add_argument("--lang", choices=["zh", "en"], help="output language")
    scan.add_argument("--deep", action="store_true", help="also measure slow items (WinSxS)")
    scan.add_argument("--json", metavar="FILE", help="also write the full report as JSON")
    return parser


def report_dir() -> Path:
    """Folder for saved reports: next to the .exe when packaged, else the current folder."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path.cwd()


def _setup_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and not stream.isatty():
            stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]


def double_click() -> int:
    """No arguments (e.g. the .exe was double-clicked): scan the system drive, save the
    report next to the program, and keep the window open."""
    lang = default_lang()
    zh = lang == "zh"
    _setup_streams()
    code = 0
    try:
        drive = os.environ.get("SYSTEMDRIVE", "C:")[:1].upper()
        print("正在扫描，请稍候……" if zh else "Scanning, please wait…", flush=True)
        report = Scanner.create_default(False).run(ScanContext.for_current_machine(drive))
        text = render(report, lang)
        print(text)
        stamp = report.scanned_at.astimezone().strftime("%Y%m%d-%H%M%S")
        folder = report_dir()
        try:
            (folder / f"CryoSpace-{stamp}.txt").write_text(text, encoding="utf-8")
            (folder / f"CryoSpace-{stamp}.json").write_text(report.to_json(), encoding="utf-8")
            print()
            print(f"结果已保存到：{folder}" if zh else f"Report saved to: {folder}")
        except OSError as exc:
            print(f"保存结果失败：{exc}" if zh else f"Could not save the report: {exc}")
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
    try:
        args = build_parser().parse_args(argv)
        drive = (args.drive or default_drive()).rstrip(":\\/").upper()
        if len(drive) != 1 or not drive.isalpha() or not drive_exists(drive):
            raise UsageError(f"drive not found: {args.drive}")
    except UsageError as exc:
        print(f"cryospace: {exc}", file=sys.stderr)
        return 1

    lang = args.lang or default_lang()
    _setup_streams()
    print("正在扫描……" if lang == "zh" else "Scanning…", file=sys.stderr, flush=True)
    ctx = ScanContext.for_current_machine(drive)
    report = Scanner.create_default(args.deep).run(ctx)
    print(render(report, lang))
    if args.json:
        try:
            Path(args.json).write_text(report.to_json(), encoding="utf-8")
        except OSError as exc:
            print(f"cryospace: cannot write {args.json}: {exc.strerror}", file=sys.stderr)
            return 1
    return 0
