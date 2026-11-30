from __future__ import annotations

from conftest import MakeCtx
from pytestqt.qtbot import QtBot
from test_scanner import GB, FixedSource, _item

from cryospace.gui.pages.home import HomePage, usage_segments
from cryospace.model import Category
from cryospace.scanner import DriveSummary, Scanner, ScanReport


def _report(make_ctx: MakeCtx, games: int = 3, free: int = 27 * GB) -> ScanReport:
    items = [
        _item("user-temp", Category.SAFE_DELETE, 30 * GB, True),
        _item("pip-cache", Category.SAFE_DELETE, 4 * GB, True),
    ]
    drive = DriveSummary("C", 238 * GB, free, 150 * GB if games else 0, games)
    return Scanner([FixedSource(*items)]).run_with_drive(make_ctx(drive="C"), drive)


def test_usage_segments_add_up(make_ctx: MakeCtx) -> None:
    seg = usage_segments(_report(make_ctx))
    assert seg.games == 150 * GB and seg.cleanable == 34 * GB and seg.free == 27 * GB
    assert seg.system == 238 * GB - 27 * GB - 150 * GB - 34 * GB


def test_home_shows_conclusion_and_legend(qtbot: QtBot, make_ctx: MakeCtx) -> None:
    page = HomePage("zh")
    qtbot.addWidget(page)
    page.show_report(_report(make_ctx), drives=["C"], system_free=27 * GB)
    text = page.visible_text()
    assert "还能再装约 1 款大作" in text  # 27 + 34 = 61 G at 50 G per game
    assert "可腾出 34.0 G" in text and "你的游戏平均大小 50.0 G" in text
    assert "游戏 150.0 G" in text and "剩余 27.0 G" in text
    assert not page.drive_box.isVisible()


def test_drive_selector_only_with_several_drives(qtbot: QtBot, make_ctx: MakeCtx) -> None:
    page = HomePage("en")
    qtbot.addWidget(page)
    page.show()
    page.show_report(_report(make_ctx), drives=["C", "E"], system_free=27 * GB)
    assert page.drive_box.isVisible() and page.drive_box.count() == 2
    with qtbot.waitSignal(page.drive_changed) as sig:
        page.drive_box.setCurrentIndex(1)
    assert sig.args == ["E"]


def test_fallback_average_is_labelled(qtbot: QtBot, make_ctx: MakeCtx) -> None:
    page = HomePage("zh")
    qtbot.addWidget(page)
    page.show_report(_report(make_ctx, games=0), drives=["C"], system_free=27 * GB)
    assert "一款大作约 60.0 G" in page.visible_text()


def test_emergency_banner_when_almost_full(qtbot: QtBot, make_ctx: MakeCtx) -> None:
    page = HomePage("zh")
    qtbot.addWidget(page)
    page.show()
    page.show_report(_report(make_ctx), drives=["C"], system_free=300 * 10**6)
    assert page.emergency.isVisible()
    page.show_report(_report(make_ctx), drives=["C"], system_free=50 * GB)
    assert not page.emergency.isVisible()


def test_buttons_emit(qtbot: QtBot) -> None:
    page = HomePage("zh")
    qtbot.addWidget(page)
    for button, signal in (
        (page.make_room_button, page.make_room_clicked),
        (page.free_up_button, page.free_up_clicked),
        (page.compress_button, page.compress_clicked),
        (page.settings_button, page.settings_clicked),
    ):
        with qtbot.waitSignal(signal):
            button.click()


def test_busy_disables_actions(qtbot: QtBot) -> None:
    page = HomePage("zh")
    qtbot.addWidget(page)
    page.set_busy(True)
    assert not page.free_up_button.isEnabled()
    page.set_busy(False)
    assert page.free_up_button.isEnabled()


def test_headline_counts_all_games_that_fit_after_cleaning(qtbot: QtBot, make_ctx: MakeCtx) -> None:
    page = HomePage("zh")
    qtbot.addWidget(page)
    # 120 G free + 34 G cleanable at 50 G per game: 3 fit in total, 1 of them thanks to cleaning
    page.show_report(_report(make_ctx, free=120 * GB), drives=["C"], system_free=120 * GB)
    text = page.visible_text()
    assert "还能再装约 3 款大作" in text
    assert "其中 1 款靠清理" in text


def test_legend_squares_use_the_bar_colours(qtbot: QtBot, make_ctx: MakeCtx) -> None:
    page = HomePage("zh")
    qtbot.addWidget(page)
    page.show_report(_report(make_ctx), drives=["C"], system_free=27 * GB)
    html = page.legend.text()
    for key in ("bar_system", "bar_games", "bar_cleanable"):
        assert page.colors[key] in html
