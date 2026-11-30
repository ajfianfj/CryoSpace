from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pytestqt.qtbot import QtBot

from cryospace import steam
from cryospace.compress.software import TargetResult
from cryospace.compress.state import Entry, State
from cryospace.gui.pages.compress import CompressPage, CompressServices
from cryospace.settings import Settings

GB = 1_000_000_000
NOW = datetime(2026, 12, 1, tzinfo=UTC)


def services(
    tmp_path: Path, runs: list[str], decompress_outcome: str = "decompressed"
) -> CompressServices:
    state = State(tmp_path / "c.json")
    state.record(Entry("soft:C:\\Apps\\Old", "C:\\Apps\\Old", "XPRESS16K", 10 * GB, 4 * GB, NOW))

    def compress_all(progress: Any) -> list[str]:
        progress("Tool: 已压缩")
        runs.append("compress")
        return ["Tool: 已压缩", "G: 已压缩"]

    def decompress(key: str) -> TargetResult | None:
        runs.append(f"decompress {key}")
        if decompress_outcome == "decompressed":
            state.remove(key)
        return TargetResult(Path("C:\\Apps\\Old"), decompress_outcome)

    return CompressServices(
        programs=lambda: [Path("C:\\Program Files\\Tool")],
        games=lambda: [steam.SteamGame(70, "G", Path("E:\\G"), Path("E:\\"), 20 * GB, None)],
        state=lambda: state,
        compress_all=compress_all,
        decompress=decompress,
    )


def test_lists_programs_games_and_compressed(qtbot: QtBot, tmp_path: Path) -> None:
    page = CompressPage("zh", services(tmp_path, []))
    qtbot.addWidget(page)
    page.reload()
    text = page.visible_text()
    assert "C:\\Program Files\\Tool" in text and "G" in text
    assert "C:\\Apps\\Old" in text and "6.0 G" in text  # saved by the earlier compression


def test_mode_combo_saves_override(qtbot: QtBot, tmp_path: Path) -> None:
    page = CompressPage("zh", services(tmp_path, []))
    qtbot.addWidget(page)
    page.reload()
    combo = page.mode_boxes["game:70"]
    combo.setCurrentIndex(combo.findData("never"))
    assert Settings.load().overrides["game:70"] == "never"
    combo.setCurrentIndex(combo.findData("default"))
    assert "game:70" not in Settings.load().overrides


def test_start_runs_in_background_and_shows_lines(qtbot: QtBot, tmp_path: Path) -> None:
    runs: list[str] = []
    page = CompressPage("zh", services(tmp_path, runs))
    qtbot.addWidget(page)
    page.reload()
    page.start_button.click()
    qtbot.waitUntil(lambda: "G: 已压缩" in page.log.toPlainText(), timeout=5000)
    assert runs == ["compress"] and page.start_button.isEnabled()


def test_decompress_partial_keeps_row_and_says_so(qtbot: QtBot, tmp_path: Path) -> None:
    runs: list[str] = []
    page = CompressPage("zh", services(tmp_path, runs, decompress_outcome="partial"))
    qtbot.addWidget(page)
    page.reload()
    page.decompress_buttons["soft:C:\\Apps\\Old"].click()
    qtbot.waitUntil(lambda: bool(runs), timeout=5000)
    qtbot.waitUntil(lambda: "部分文件没能解压" in page.log.toPlainText(), timeout=5000)
    assert "soft:C:\\Apps\\Old" in page.decompress_buttons


def test_decompress_done_removes_row(qtbot: QtBot, tmp_path: Path) -> None:
    page = CompressPage("zh", services(tmp_path, []))
    qtbot.addWidget(page)
    page.reload()
    page.decompress_buttons["soft:C:\\Apps\\Old"].click()
    qtbot.waitUntil(lambda: "soft:C:\\Apps\\Old" not in page.decompress_buttons, timeout=5000)
