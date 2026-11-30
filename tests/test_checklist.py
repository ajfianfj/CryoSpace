from __future__ import annotations

from collections.abc import Callable, Iterable

from conftest import MakeCtx
from test_scanner import GB, FixedSource, _drive

from cryospace import checklist
from cryospace.clean.actions import ActionResult, Outcome
from cryospace.clean.executor import RunResult
from cryospace.model import Category, ScanItem, Status, Text
from cryospace.scanner import Scanner, ScanReport


def _item(
    item_id: str,
    category: Category,
    size: int,
    checked: bool,
    permanent: bool = False,
    title: str | None = None,
) -> ScanItem:
    name = title or item_id
    return ScanItem(
        item_id,
        category,
        Text(name, name),
        Text("e", "e"),
        size,
        Status.MEASURED,
        checked,
        permanent,
        "C",
    )


ITEMS = [
    _item("user-temp", Category.SAFE_DELETE, 30 * GB, True, title="用户临时文件"),  # row 1
    _item("pip-cache", Category.SAFE_DELETE, 4 * GB, True),  # row 2
    _item("shader-nvidia", Category.SHADER_CACHE, 2 * GB, False),  # row 3
    _item("restore-points", Category.SYSTEM, 10 * GB, False, permanent=True),  # row 4
    _item("compress-software", Category.COMPRESSION, 8 * GB, True),  # row 5, unavailable
]


def _report(make_ctx: MakeCtx, items: Iterable[ScanItem] = ITEMS) -> ScanReport:
    return Scanner([FixedSource(*items)]).run_with_drive(make_ctx(drive="C"), _drive(27 * GB))


def _script(*answers: str) -> tuple[Callable[[str], str], list[str]]:
    shown: list[str] = []
    it = iter(answers)

    def ask(prompt: str) -> str:
        shown.append(prompt)
        return next(it)

    return ask, shown


def test_starts_from_default_ticks(make_ctx: MakeCtx) -> None:
    ask, shown = _script("")
    assert checklist.select(_report(make_ctx), "zh", ask, shown.append) == [
        "user-temp",
        "pip-cache",
    ]
    screen = "\n".join(shown)
    assert "用户临时文件" in screen
    assert "user-temp" not in screen  # ids are never shown


def test_toggle_numbers_and_finish(make_ctx: MakeCtx) -> None:
    ask, shown = _script("2 4", "")
    assert checklist.select(_report(make_ctx), "zh", ask, shown.append) == [
        "user-temp",
        "restore-points",
    ]


def test_commas_and_chinese_commas_accepted(make_ctx: MakeCtx) -> None:
    ask, shown = _script("1，2,3", "")
    assert checklist.select(_report(make_ctx), "zh", ask, shown.append) == ["shader-nvidia"]


def test_unavailable_rows_cannot_be_ticked(make_ctx: MakeCtx) -> None:
    ask, shown = _script("5", "")
    result = checklist.select(_report(make_ctx), "zh", ask, shown.append)
    assert result == ["user-temp", "pip-cache"]
    screen = "\n".join(shown)
    assert "下一版本提供" in screen


def test_tick_all_skips_shader_caches(make_ctx: MakeCtx) -> None:
    ask, shown = _script("n", "a", "")
    assert checklist.select(_report(make_ctx), "zh", ask, shown.append) == [
        "user-temp",
        "pip-cache",
        "restore-points",
    ]


def test_live_total_updates(make_ctx: MakeCtx) -> None:
    ask, shown = _script("2", "")
    checklist.select(_report(make_ctx), "zh", ask, shown.append)
    screen = "\n".join(shown)
    # free 27 G, average 60 G: 34 G ticked -> 1 more game; 30 G ticked -> 0 more
    assert "已勾选可腾出 34.0 G → 还能再装 1 款" in screen
    assert "已勾选可腾出 30.0 G → 还能再装 0 款" in screen


def test_nothing_available_returns_none_without_asking(make_ctx: MakeCtx) -> None:
    ask, shown = _script()
    report = _report(make_ctx, [ITEMS[4]])  # only compress-software, not available yet
    assert checklist.select(report, "zh", ask, shown.append) is None
    assert any("没有可以清理" in s for s in shown)


def test_quit_returns_none(make_ctx: MakeCtx) -> None:
    ask, shown = _script("q")
    assert checklist.select(_report(make_ctx), "zh", ask, shown.append) is None


def test_empty_selection_asks_again(make_ctx: MakeCtx) -> None:
    ask, shown = _script("n", "", "3", "")
    assert checklist.select(_report(make_ctx), "zh", ask, shown.append) == ["shader-nvidia"]
    assert any("还没有勾选" in s for s in shown)


def test_invalid_input_gives_hint(make_ctx: MakeCtx) -> None:
    ask, shown = _script("99", "abc", "")
    checklist.select(_report(make_ctx), "en", ask, shown.append)
    assert sum("1-5" in s for s in shown) >= 2


def test_permanent_needs_typed_yes() -> None:
    perm = [ITEMS[0], ITEMS[3]]
    ask, shown = _script("y")
    assert not checklist.confirm(perm, "zh", ask, shown.append)
    ask, shown = _script("yes")
    assert checklist.confirm(perm, "zh", ask, shown.append)
    assert any("永久无法撤销" in s for s in shown)


def test_non_permanent_confirms_with_enter() -> None:
    ask, shown = _script("")
    assert checklist.confirm([ITEMS[0]], "zh", ask, shown.append)
    ask, shown = _script("n")
    assert not checklist.confirm([ITEMS[0]], "zh", ask, shown.append)


def test_result_render_shows_actual_freed_and_undo_hint() -> None:
    run = RunResult(
        "C",
        [
            ActionResult("user-temp", Outcome.DONE, 5 * GB),
            ActionResult(
                "hiberfil-reduced", Outcome.DONE, 3 * GB, undo=["powercfg", "/h", "/type", "full"]
            ),
            ActionResult(
                "windows-temp",
                Outcome.SKIPPED_NO_ADMIN,
                None,
                Text("没有获得管理员授权", "no admin"),
            ),
        ],
        {"C": 27 * GB},
        {"C": 35 * GB},
        True,
    )
    titles = {
        "user-temp": Text("用户临时文件", "Temp"),
        "hiberfil-reduced": Text("缩小休眠文件", "Hibernation"),
        "windows-temp": Text("系统临时文件", "Windows temp"),
    }
    out = checklist.render_result(run, titles, 60 * GB, "zh")
    assert "用户临时文件" in out and "完成" in out and "5.0 G" in out
    assert "跳过（没有管理员授权）" in out
    assert "实际腾出 8.0 G" in out
    assert "多装 0 款" in out
    assert "undo" in out and "缩小休眠文件" in out


def test_preselect_and_need_show_missing(make_ctx: MakeCtx) -> None:
    ask, shown = _script("")
    result = checklist.select(
        _report(make_ctx),
        "zh",
        ask,
        shown.append,
        preselect=["pip-cache", "restore-points"],
        need_bytes=20 * GB,
    )
    assert result == ["pip-cache", "restore-points"]
    assert any("已勾选可腾出 14.0 G，还差 6.0 G" in s for s in shown)


def test_need_met_says_enough(make_ctx: MakeCtx) -> None:
    ask, shown = _script("")
    checklist.select(_report(make_ctx), "zh", ask, shown.append, need_bytes=10 * GB)
    assert any("已经够了" in s for s in shown)


UNINSTALL = _item(
    "uninstall-70", Category.UNINSTALL, 50 * GB, False, permanent=True, title="大游戏"
)


def test_tick_all_never_ticks_uninstall(make_ctx: MakeCtx) -> None:
    ask, shown = _script("a", "")
    result = checklist.select(_report(make_ctx, [*ITEMS, UNINSTALL]), "zh", ask, shown.append)
    assert result is not None and "uninstall-70" not in result


def test_uninstall_safety_synced_needs_nothing() -> None:
    from cryospace.steam_cloud import CloudStatus

    ask, shown = _script()
    assert (
        checklist.uninstall_safety(
            [UNINSTALL], {"uninstall-70": CloudStatus.SYNCED}, "zh", ask, shown.append
        )
        == []
    )


def test_uninstall_safety_requires_phrase_and_offers_backup() -> None:
    from cryospace.steam_cloud import CloudStatus

    status = {"uninstall-70": CloudStatus.NONE}
    ask, shown = _script("yes")
    assert checklist.uninstall_safety([UNINSTALL], status, "zh", ask, shown.append) is None
    assert any("大游戏" in s for s in shown)
    ask, shown = _script("我了解存档可能丢失", "y")
    assert checklist.uninstall_safety([UNINSTALL], status, "zh", ask, shown.append) == [
        "uninstall-70"
    ]
    ask, shown = _script("我了解存档可能丢失", "")
    assert checklist.uninstall_safety([UNINSTALL], status, "zh", ask, shown.append) == []


def test_uninstall_rows_show_cloud_caveat(make_ctx: MakeCtx) -> None:
    from dataclasses import replace

    game = replace(UNINSTALL, caveat=Text("云存档已同步（3 个文件）；约 67 分钟", "synced"))
    ask, shown = _script("q")
    checklist.select(_report(make_ctx, [*ITEMS, game]), "zh", ask, shown.append)
    assert any("云存档已同步（3 个文件）" in s for s in shown)
