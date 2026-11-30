"""Terminal checklist: tick items, confirm, and show what cleaning really freed."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence

from cryospace.clean.actions import Outcome, action_for
from cryospace.clean.executor import RunResult
from cryospace.display import CATEGORY_NAMES, PERMANENT, gb, size_text
from cryospace.model import Category, ScanItem, Text
from cryospace.scanner import ScanReport, games_gained
from cryospace.steam_cloud import CloudStatus

Ask = Callable[[str], str]
Show = Callable[[str], None]

OUTCOME_TEXT = {
    Outcome.DONE: Text("完成", "done"),
    Outcome.PARTIAL: Text("部分完成", "partly done"),
    Outcome.SKIPPED: Text("跳过", "skipped"),
    Outcome.SKIPPED_NO_ADMIN: Text("跳过（没有管理员授权）", "skipped (no admin permission)"),
    Outcome.FAILED: Text("失败", "failed"),
    Outcome.NOT_AVAILABLE: Text("下一版本提供", "coming later"),
}
OUTCOME_MARK = {Outcome.DONE: "✓", Outcome.PARTIAL: "✓", Outcome.FAILED: "✗"}
LATER = Text("（下一版本提供）", " (coming in a later version)")


def is_available(item: ScanItem) -> bool:
    return action_for(item.id) is not None


def default_ids(report: ScanReport) -> list[str]:
    """Pre-ticked items this version can run, in row order. Shader caches are never in it
    (they are off by default anyway; user decision 2026-11-30)."""
    return [
        i.id
        for i in _ordered(report)
        if i.default_checked and is_available(i) and i.category is not Category.SHADER_CACHE
    ]


def _ordered(report: ScanReport) -> list[ScanItem]:
    """Rows in category order, the same order the scan report prints."""
    return [i for t in report.totals for i in report.items if i.category is t.category]


def _row(n: int, item: ScanItem, ticked: bool, drive: str, lang: str) -> str:
    zh = lang == "zh"
    if not is_available(item):
        return f"  {n:>2} —  {item.title.for_lang(lang)}  {size_text(item, lang)}" + (
            LATER.for_lang(lang)
        )
    tags = []
    if item.permanent:
        tags.append(PERMANENT.for_lang(lang))
    if item.frees_other_drive(drive):
        tags.append(
            f"[腾出的是 {item.frees_drive} 盘]" if zh else f"[frees drive {item.frees_drive}]"
        )
    tag_text = (" " + " ".join(tags)) if tags else ""
    mark = "☑" if ticked else "☐"
    return f"  {n:>2} {mark} {item.title.for_lang(lang)}  {size_text(item, lang)}{tag_text}"


def _summary(
    report: ScanReport,
    rows: Sequence[ScanItem],
    ticked: set[str],
    lang: str,
    need_bytes: int | None = None,
) -> str:
    drive = report.drive
    reclaim = sum(
        i.bytes or 0 for i in rows if i.id in ticked and not i.frees_other_drive(drive.drive)
    )
    if need_bytes is not None:
        short = max(0, need_bytes - reclaim)
        if lang == "zh":
            tail = f"还差 {gb(short)}" if short else "已经够了"
            return f"已勾选可腾出 {gb(reclaim)}，{tail}"
        tail = f"{gb(short)} still missing" if short else "that is enough"
        return f"Ticked items free {gb(reclaim)}; {tail}"
    more = games_gained(drive.free_bytes, reclaim, report.capacity.average_game_bytes)
    if lang == "zh":
        return f"已勾选可腾出 {gb(reclaim)} → 还能再装 {more} 款大作"
    return f"Ticked items free {gb(reclaim)} → room for {more} more big games"


def _screen(
    report: ScanReport,
    rows: Sequence[ScanItem],
    ticked: set[str],
    lang: str,
    need_bytes: int | None = None,
) -> str:
    lines = [_summary(report, rows, ticked, lang, need_bytes), ""]
    category: Category | None = None
    for n, item in enumerate(rows, 1):
        if item.category is not category:
            category = item.category
            lines.append(f"【{CATEGORY_NAMES[category].for_lang(lang)}】")
        lines.append(_row(n, item, item.id in ticked, report.drive.drive, lang))
        if item.category is Category.UNINSTALL and item.caveat:
            lines.append(f"        {item.caveat.for_lang(lang)}")
    return "\n".join(lines)


def select(
    report: ScanReport,
    lang: str,
    ask: Ask,
    show: Show,
    preselect: Iterable[str] | None = None,
    need_bytes: int | None = None,
) -> list[str] | None:
    """Let the user tick items. Returns ticked ids in row order, or ``None`` to quit.

    ``preselect`` replaces the default ticks (make-room suggestions); ``need_bytes`` makes
    the summary line show how much is still missing.
    """
    zh = lang == "zh"
    rows = _ordered(report)
    available = {i.id for i in rows if is_available(i)}
    start = default_ids(report) if preselect is None else preselect
    ticked = {i for i in start if i in available}
    if not any(is_available(i) for i in rows):
        show("这次没有可以清理的项目。" if zh else "Nothing can be cleaned this time.")
        return None
    prompt = (
        "输入编号勾选/取消（可输入多个，用空格隔开）；a = 全选，n = 全不选，"
        "回车 = 开始清理，q = 退出："
        if zh
        else "Type numbers to tick/untick (several allowed); a = all, n = none, "
        "Enter = start, q = quit: "
    )
    hint = (
        f"请输入 1-{len(rows)} 之间的编号，或 a / n / q。"
        if zh
        else f"Type numbers 1-{len(rows)}, or a / n / q."
    )
    show(_screen(report, rows, ticked, lang, need_bytes))
    while True:
        answer = ask(prompt).strip().lower()
        if answer == "q":
            return None
        if answer == "":
            if ticked:
                return [i.id for i in rows if i.id in ticked]
            show("还没有勾选任何项目。" if zh else "Nothing is ticked yet.")
            continue
        if answer == "a":
            # Never part of "tick all": shader caches (user decision 2026-11-30) and
            # uninstalling games (each one must be ticked on purpose).
            ticked = {
                i.id
                for i in rows
                if is_available(i) and i.category not in (Category.SHADER_CACHE, Category.UNINSTALL)
            }
        elif answer == "n":
            ticked = set()
        else:
            parts = [p for p in re.split(r"[\s,，、]+", answer) if p]
            if not parts or not all(p.isdigit() and 1 <= int(p) <= len(rows) for p in parts):
                show(hint)
                continue
            for p in parts:
                item = rows[int(p) - 1]
                if not is_available(item):
                    show(
                        f"第 {p} 项下一版本提供，暂时不能勾选。"
                        if zh
                        else f"Item {p} is coming in a later version."
                    )
                    continue
                ticked ^= {item.id}
        show(_screen(report, rows, ticked, lang, need_bytes))


def confirm(
    items: Sequence[ScanItem], lang: str, ask: Ask, show: Show, *, require_y: bool = False
) -> bool:
    """``require_y``: Enter alone does not confirm (double-click mode, where people are
    used to pressing Enter to close the window)."""
    zh = lang == "zh"
    lines = ["将要清理：" if zh else "About to clean:"]
    lines += [f"  • {i.title.for_lang(lang)}  {size_text(i, lang)}" for i in items]
    permanent = [i for i in items if i.permanent]
    if permanent:
        lines += ["", "以下项目永久无法撤销：" if zh else "These cannot be undone:"]
        lines += [f"  ! {i.title.for_lang(lang)}" for i in permanent]
        show("\n".join(lines))
        answer = ask("输入 yes 继续，其他任意键取消：" if zh else "Type yes to continue: ")
        return answer.strip().lower() == "yes"
    show("\n".join(lines))
    if require_y:
        answer = ask(
            "输入 y 开始清理，其他任意键取消："
            if zh
            else "Type y to start, anything else cancels: "
        )
        return answer.strip().lower() in ("y", "yes")
    answer = ask("按回车开始，输入 n 取消：" if zh else "Press Enter to start, n to cancel: ")
    return answer.strip().lower() in ("", "y", "yes")


def render_result(
    run: RunResult, titles: Mapping[str, Text], average_game_bytes: int, lang: str
) -> str:
    zh = lang == "zh"
    lines = ["清理结果：" if zh else "Result:"]
    for r in run.results:
        title = titles.get(r.item_id, Text(r.item_id, r.item_id)).for_lang(lang)
        mark = OUTCOME_MARK.get(r.outcome, "·")
        detail = gb(r.freed_bytes) if r.freed_bytes else ""
        if r.message:
            detail = (detail + "  " if detail else "") + r.message.for_lang(lang)
        lines.append(
            f"  {mark} {title}  {OUTCOME_TEXT[r.outcome].for_lang(lang)}  {detail}".rstrip()
        )
    freed = run.freed_on(run.drive)
    more = games_gained(run.free_before.get(run.drive, 0), freed, average_game_bytes)
    lines.append("")
    if zh:
        lines.append(f"实际腾出 {gb(freed)}（{run.drive} 盘），比清理前多装 {more} 款大作")
    else:
        lines.append(f"Actually freed {gb(freed)} on {run.drive}:, room for {more} more big games")
    for drive in run.free_after:
        if drive != run.drive and run.freed_on(drive):
            lines.append(
                f"另外 {drive} 盘腾出 {gb(run.freed_on(drive))}"
                if zh
                else f"Also freed {gb(run.freed_on(drive))} on {drive}:"
            )
    undoable = [
        titles.get(r.item_id, Text(r.item_id, r.item_id)).for_lang(lang)
        for r in run.results
        if r.undo and r.outcome in (Outcome.DONE, Outcome.PARTIAL)
    ]
    if undoable:
        names = "、".join(undoable) if zh else ", ".join(undoable)
        lines.append(
            f"可以撤销：{names}（在命令行运行 CryoSpace.exe undo）"
            if zh
            else f"Can be undone: {names} (run `CryoSpace.exe undo`)"
        )
    return "\n".join(lines)


CONFIRM_PHRASE = Text("我了解存档可能丢失", "I understand")


def uninstall_safety(
    items: Sequence[ScanItem],
    statuses: Mapping[str, CloudStatus],
    lang: str,
    ask: Ask,
    show: Show,
) -> list[str] | None:
    """Spec §7 cloud-save check before uninstalling.

    Games whose cloud saves aren't confirmed synced get a warning; the user must type the
    confirmation phrase, then may back their saves up. Returns the item ids to back up, or
    ``None`` if the user did not confirm.
    """
    zh = lang == "zh"
    at_risk = [
        i
        for i in items
        if i.category is Category.UNINSTALL
        and statuses.get(i.id, CloudStatus.UNKNOWN) is not CloudStatus.SYNCED
    ]
    if not at_risk:
        return []
    lines = [
        "⚠⚠ 下面这些游戏没有确认同步的云存档，卸载后存档可能丢失："
        if zh
        else "⚠⚠ These games have no confirmed cloud saves; saves may be lost:"
    ]
    lines += [f"  ⚠ {i.title.for_lang(lang)}" for i in at_risk]
    show("\n".join(lines))
    phrase = CONFIRM_PHRASE.for_lang(lang)
    answer = ask(
        f"输入“{phrase}”继续，其他任意键取消：" if zh else f"Type '{phrase}' to continue: "
    )
    if answer.strip() != phrase:
        return None
    backup = ask(
        "要先把这些游戏的存档复制到 文档\\CryoSpace 存档备份 吗？输入 y 备份，回车跳过："
        if zh
        else "Copy these games' saves to Documents\\CryoSpace 存档备份 first? y = back up: "
    )
    return [i.id for i in at_risk] if backup.strip().lower() in ("y", "yes") else []
