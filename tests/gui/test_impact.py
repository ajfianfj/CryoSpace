"""The impact grade shown next to each thing that can be compressed."""

from __future__ import annotations

import os
import time
from pathlib import Path

from conftest import MakeCtx
from pytestqt.qtbot import QtBot
from test_compress_page import page_for, services

from cryospace.compress import impact
from cryospace.compress.impact import Impact, Level, Survey
from cryospace.gui.dialogs.compress_scope import CompressScopeDialog
from cryospace.model import Text
from cryospace.settings import Settings
from cryospace.sources.drive_compress import DriveCompressionSource

GB = 1_000_000_000
NOW = time.time()
DAY = 86400


def _file(path: Path, size: int, age_days: float = 400, edited: bool = False) -> Path:
    """A file of ``size`` bytes that takes no real space, last written ``age_days`` ago.
    ``edited``: it was created long before that (so the last write was an edit)."""
    from cryospace import win32

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as f:
        f.truncate(size)
    when = NOW - age_days * DAY
    os.utime(path, (when, when))
    win32.set_times(path, created=when - (30 * DAY if edited else 0), modified=when)
    return path


# --- looking through a folder ----------------------------------------------------------------


def test_survey_counts_sizes_dates_and_kinds(tmp_path: Path) -> None:
    _file(tmp_path / "a" / "old.bin", 1000)
    _file(tmp_path / "a" / "new.bin", 500, age_days=3)
    _file(tmp_path / "a" / "edited.bin", 70, age_days=3, edited=True)
    _file(tmp_path / "a" / "edited-long-ago.bin", 0, age_days=300, edited=True)
    _file(tmp_path / "film.MP4", 2000)
    _file(tmp_path / "vm" / "disk.vmdk", impact.BIG)
    _file(tmp_path / "vm" / "small.db", 10)  # a small database is not felt
    found = impact.survey(tmp_path, NOW)
    assert found.bytes == 3580 + impact.BIG
    assert found.new_bytes == 570 and found.edited_bytes == 70 and found.media_bytes == 2000
    assert found.rewritten == [("disk.vmdk", impact.BIG)] and found.edited_giants == []


def test_survey_notices_a_very_big_file_that_was_just_edited(tmp_path: Path) -> None:
    _file(tmp_path / "log.bin", impact.VERY_BIG, age_days=2, edited=True)
    _file(tmp_path / "downloaded-model.bin", impact.VERY_BIG, age_days=2)  # new, not edited
    _file(tmp_path / "archive.bin", impact.VERY_BIG, age_days=200, edited=True)
    assert impact.survey(tmp_path, NOW).edited_giants == [("log.bin", impact.VERY_BIG)]


def test_survey_of_a_missing_folder_is_empty(tmp_path: Path) -> None:
    assert impact.survey(tmp_path / "nope", NOW) == Survey()


# --- the grades ------------------------------------------------------------------------------


def test_ordinary_program_is_low() -> None:
    result = impact.grade("programs", Survey(bytes=5 * GB))
    assert result.level is Level.LOW and result.label.zh == "影响小"
    assert "启动反而更快" in result.detail.zh


def test_game_is_medium_without_looking_inside() -> None:
    result = impact.grade("games", None)
    assert result.level is Level.MEDIUM and result.label.zh == "有些影响"
    assert "先在你的电脑上测速" in result.detail.zh and "更新下来的新文件" in result.detail.zh


def test_virtual_machine_disks_are_high_and_say_exactly_why() -> None:
    found = Survey(
        bytes=130 * GB,
        rewritten=[("Win11.vmdk", 80 * GB), ("data.vhdx", 40 * GB), ("old.vmdk", 10 * GB)],
    )
    result = impact.grade("folders", found)
    assert result.level is Level.HIGH and result.label.zh == "影响大"
    text = result.detail.zh
    assert "Win11.vmdk（80.0 G）、data.vhdx（40.0 G） 等 3 个" in text
    assert "先把整个文件解压回原样" in text  # what happens
    assert "卡很久" in text and "最大的一个要 80.0 G" in text  # what it costs
    assert "省下的空间也马上还回去" in text and "建议不要压缩它" in text  # what to do
    assert "Win11.vmdk (80.0 G)" in result.detail.en


def test_very_big_file_that_keeps_being_edited_is_high() -> None:
    result = impact.grade("folders", Survey(bytes=9 * GB, edited_giants=[("cache.bin", 8 * GB)]))
    assert result.level is Level.HIGH
    assert "最近两周还被改写过的超大文件" in result.detail.zh and "cache.bin" in result.detail.zh


def test_folder_whose_files_are_edited_a_lot_is_medium() -> None:
    found = Survey(bytes=10 * GB, new_bytes=4 * GB, edited_bytes=4 * GB)
    result = impact.grade("folders", found)
    assert result.level is Level.MEDIUM
    assert "约占 40%" in result.detail.zh and "保存比较大的文件时会慢一点" in result.detail.zh
    small = impact.grade("folders", Survey(bytes=1000, new_bytes=1000, edited_bytes=1000))
    assert small.level is Level.LOW  # too small to matter


def test_freshly_installed_program_is_still_low() -> None:
    result = impact.grade("programs", Survey(bytes=5 * GB, new_bytes=5 * GB))
    assert result == impact.PROGRAM  # new files are not edits


def test_folder_that_mostly_gets_new_files_is_low_but_says_the_saving_shrinks() -> None:
    result = impact.grade("folders", Survey(bytes=10 * GB, new_bytes=8 * GB))
    assert result.level is Level.LOW
    assert "用起来没有影响" in result.detail.zh and "约占 80%" in result.detail.zh
    assert "省下的空间会慢慢变少" in result.detail.zh


def test_quiet_folder_is_low_and_media_says_there_is_little_to_gain() -> None:
    quiet = impact.grade("folders", Survey(bytes=10 * GB))
    assert quiet.level is Level.LOW and "很少改动" in quiet.detail.zh
    media = impact.grade("folders", Survey(bytes=10 * GB, media_bytes=9 * GB))
    assert media.level is Level.LOW and "基本省不了空间" in media.detail.zh


def test_grade_path_looks_inside_programs_and_folders_only(tmp_path: Path) -> None:
    _file(tmp_path / "vm" / "disk.vmdk", impact.BIG)
    assert impact.grade_path(tmp_path, "folders", NOW).level is Level.HIGH
    assert impact.grade_path(tmp_path, "programs", NOW).level is Level.HIGH
    assert impact.grade_path(tmp_path, "games", NOW).level is Level.MEDIUM


# --- on the compression page -----------------------------------------------------------------

HARD = Impact(Level.HIGH, Text("里面有虚拟机磁盘：Win11.vmdk（80.0 G）。建议不要压缩它。", "vm"))


def _grades(path: Path, kind: str) -> Impact:
    if kind == "folders":
        return HARD
    return impact.grade(kind, None)


def _labels(widget: object, name: str) -> list[str]:
    from PySide6.QtWidgets import QLabel, QWidget

    assert isinstance(widget, QWidget)
    return [w.text() for w in widget.findChildren(QLabel) if w.objectName() == name]


def test_every_row_gets_its_grade_next_to_the_name(qtbot: QtBot, tmp_path: Path) -> None:
    settings = Settings.load()
    settings.extra_folders = ["E:\\VM"]
    settings.save()
    page = page_for(qtbot, tmp_path)
    page.services.impact = _grades
    page.grades.grade = _grades
    page.reload()
    qtbot.waitUntil(lambda: bool(_labels(page, "impact_high")), timeout=5000)
    assert _labels(page, "impact_low") == ["影响小"]  # the program
    assert _labels(page, "impact_medium") == ["有些影响"]  # the game
    assert _labels(page, "impact_high") == ["影响大"]  # the folder with the VM
    text = page.visible_text()
    assert "里面有虚拟机磁盘：Win11.vmdk（80.0 G）。建议不要压缩它。" in text  # spelled out
    assert "先在你的电脑上测速" in text  # the medium one is explained too
    assert "启动反而更快" not in text  # the low one keeps its sentence in the tooltip
    assert "其中 1 项压缩后影响大（见下面红字），建议点它旁边的「不压缩」。" in page.summary.text()

    page.never_buttons["folder:E:\\VM"].click()  # onto the do-not-compress list
    assert "影响大（见下面红字）" not in page.summary.text()
    assert _labels(page, "impact_high") == ["影响大"]  # still graded there


def test_rows_say_checking_until_the_grades_arrive(qtbot: QtBot, tmp_path: Path) -> None:
    import threading

    gate = threading.Event()

    def slow(path: Path, kind: str) -> Impact:
        gate.wait(5)
        return impact.grade(kind, None)

    from cryospace.gui.pages.compress import CompressPage

    made = services(tmp_path, [])
    made.impact = slow
    page = CompressPage("zh", made)
    qtbot.addWidget(page)
    page.reload()
    assert "评估中…" in page.visible_text() and not _labels(page, "impact_low")
    gate.set()
    qtbot.waitUntil(lambda: _labels(page, "impact_low") == ["影响小"], timeout=5000)
    assert "评估中…" not in page.visible_text()


def test_whitelist_dialog_shows_grades_too(qtbot: QtBot, tmp_path: Path) -> None:
    settings = Settings.load()
    settings.extra_folders = ["E:\\VM"]
    settings.save()
    made = services(tmp_path, [])
    made.impact = _grades
    dialog = CompressScopeDialog("zh", "E", made)
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: bool(_labels(dialog, "impact_high")), timeout=5000)
    assert _labels(dialog, "impact_medium") == ["有些影响"]
    assert _labels(dialog, "danger") == [HARD.detail.zh]
    dialog.boxes["folder:E:\\VM"].setChecked(False)  # ticks survive the refresh
    dialog._fill()
    assert not dialog.boxes["folder:E:\\VM"].isChecked()


# --- in the checklist ------------------------------------------------------------------------


def test_checklist_row_warns_about_hard_hit_folders(
    make_ctx: MakeCtx, fake_env: dict[str, str], tmp_path: Path
) -> None:
    vm = tmp_path / "VM"
    _file(vm / "Win11.vmdk", impact.BIG)
    settings = Settings(path=Path(fake_env["LOCALAPPDATA"]) / "CryoSpace" / "settings.json")
    settings.extra_folders = [str(vm)]
    settings.save()
    [row] = DriveCompressionSource.load_default().scan(make_ctx())
    assert row.caveat is not None
    assert "有 1 项压缩后影响大（VM）" in row.caveat.zh and "把它们去掉" in row.caveat.zh

    settings.overrides[f"folder:{vm}"] = "never"
    settings.save()
    [row] = DriveCompressionSource.load_default().scan(make_ctx())
    assert row.caveat is None  # left out already: nothing to warn about
