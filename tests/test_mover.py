"""Moving a folder to another place and leaving a link: nothing is lost at any step."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from conftest import FakeRunner, real_copy_tree
from test_compress_targets import _hash, _program

from cryospace.model import CommandResult
from cryospace.transfer import mover
from cryospace.transfer.mover import Entry, Journal

NOW = datetime(2026, 12, 6, tzinfo=UTC)
ROOMY = 10**12


def _free(drive: str) -> int:
    return ROOMY


def _setup(tmp_path: Path) -> tuple[Path, Path, Journal]:
    src = _program(tmp_path / "old" / "Tool")
    (src / "empty").mkdir()
    dst = tmp_path / "new" / "CryoSpace Moved" / "C" / "Tool"
    return src, dst, Journal(tmp_path / "data" / "transfers.json")


def _move(src: Path, dst: Path, journal: Journal, **kw: Any) -> mover.MoveResult:
    return mover.move(src, dst, journal, kw.pop("running", set()), kw.pop("free", _free), **kw)


def _back(src: Path, journal: Journal, **kw: Any) -> mover.MoveResult:
    return mover.move_back(src, journal, kw.pop("running", set()), kw.pop("free", _free), **kw)


def _touch_after_compare(monkeypatch: pytest.MonkeyPatch, change: Any) -> None:
    """Run ``change`` right after the full comparison passed, as a busy program would."""
    real = mover.difference

    def compare_then_change(a: Any, b: Any) -> str | None:
        result = real(a, b)
        change()
        return result

    monkeypatch.setattr(mover, "difference", compare_then_change)


# --- where things go -------------------------------------------------------------------------


def test_destination_mirrors_the_original_path() -> None:
    assert mover.destination("C:\\Users\\me\\Downloads", "e") == Path(
        "E:\\CryoSpace Moved\\C\\Users\\me\\Downloads"
    )


def test_admin_destination_is_one_level_under_its_own_root() -> None:
    assert mover.destination("C:\\Program Files\\7-Zip", "E", admin=True) == Path(
        "E:\\CryoSpace Moved Programs\\C - Program Files - 7-Zip"
    )


# --- moving ----------------------------------------------------------------------------------


def test_move_leaves_a_link_and_identical_files(tmp_path: Path) -> None:
    src, dst, journal = _setup(tmp_path)
    before = _hash(src)
    said: list[str] = []
    result = _move(src, dst, journal, progress=said.append, now=NOW)
    assert result.outcome == "moved" and result.ok and not result.leftover
    assert result.bytes == sum(f.stat().st_size for f in dst.rglob("*") if f.is_file())
    assert mover.is_junction_to(src, dst)
    assert _hash(dst) == before
    assert _hash(src) == before  # read through the link
    assert (dst / "empty").is_dir()
    assert not (tmp_path / "old" / "Tool.cryospace-old").exists()
    entry = Journal.load(journal.path).get(src)
    assert entry is not None and entry.state == "moved" and entry.dst == str(dst)
    assert any("正在复制" in line for line in said) and any("比对" in line for line in said)


def test_not_enough_room_changes_nothing(tmp_path: Path) -> None:
    src, dst, journal = _setup(tmp_path)
    result = _move(src, dst, journal, free=lambda drive: mover.HEADROOM)
    assert result.outcome == "no_space" and result.bytes > 0
    assert src.is_dir() and not mover.is_link(src) and not dst.exists()
    assert journal.entries == {}


def test_running_program_is_not_moved(tmp_path: Path) -> None:
    src, dst, journal = _setup(tmp_path)
    running = {os.path.normcase(str(src / "app.exe"))}
    assert _move(src, dst, journal, running=running).outcome == "in_use"
    assert not dst.exists() and not mover.is_link(src)


def test_junctions_inside_are_made_again_in_the_copy(tmp_path: Path) -> None:
    src, dst, journal = _setup(tmp_path)
    elsewhere = _program(tmp_path / "elsewhere")
    mover._make_junction(src / "My Music", elsewhere)  # like the ones inside Documents
    mover._make_junction(src / "res" / "self", src / "empty")  # points back into the folder
    result = _move(src, dst, journal)
    assert result.outcome == "moved"
    assert mover.is_junction_to(dst / "My Music", elsewhere)
    assert mover.is_junction_to(dst / "res" / "self", src / "empty")
    assert (src / "res" / "self").is_dir() and (src / "My Music" / "core.dll").is_file()
    assert (elsewhere / "core.dll").is_file()  # what a junction points to is never touched
    assert _back(src, journal).outcome == "returned"
    assert mover.is_junction_to(src / "My Music", elsewhere) and not mover.is_link(src)
    assert (elsewhere / "core.dll").is_file() and not dst.exists()


def test_folder_with_a_symlink_inside_is_refused(tmp_path: Path) -> None:
    src, dst, journal = _setup(tmp_path)
    try:
        os.symlink(src / "core.dll", src / "alias.dll")
    except OSError:
        pytest.skip("this account may not create symlinks")
    assert _move(src, dst, journal).outcome == "has_links"
    assert not dst.exists() and not mover.is_link(src)


def test_junction_changed_during_the_copy_cancels_the_move(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src, dst, journal = _setup(tmp_path)
    one, two = _program(tmp_path / "one"), _program(tmp_path / "two")
    mover._make_junction(src / "link", one)

    def repoint() -> None:
        os.rmdir(src / "link")
        mover._make_junction(src / "link", two)

    _touch_after_compare(monkeypatch, repoint)
    assert _move(src, dst, journal).outcome == "changed"
    assert mover.is_junction_to(src / "link", two) and not dst.exists()


def test_copy_that_differs_is_thrown_away(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src, dst, journal = _setup(tmp_path)
    before = _hash(src)

    def bad_copy(a: Path, b: Path, runner: Any = None) -> None:
        import shutil

        shutil.copytree(a, b)
        data = (b / "core.dll").read_bytes()
        (b / "core.dll").write_bytes(b"X" + data[1:])  # same size, one byte different

    monkeypatch.setattr(mover, "_copy_tree", bad_copy)
    result = _move(src, dst, journal)
    assert result.outcome == "verify_failed" and "core.dll" in result.detail
    assert not dst.exists() and not (tmp_path / "new" / "CryoSpace Moved" / "C").exists()
    assert not mover.is_link(src) and _hash(src) == before
    assert journal.entries == {}


def test_failed_copy_is_thrown_away(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src, dst, journal = _setup(tmp_path)

    def broken(a: Path, b: Path, runner: Any = None) -> None:
        b.mkdir(parents=True)
        (b / "half").write_bytes(b"x")
        raise mover.CopyError("robocopy 16")

    monkeypatch.setattr(mover, "_copy_tree", broken)
    result = _move(src, dst, journal)
    assert result.outcome == "copy_failed" and "robocopy 16" in result.detail
    assert not dst.exists() and (src / "core.dll").is_file() and journal.entries == {}


def test_folder_in_use_stays_where_it_is(tmp_path: Path) -> None:
    src, dst, journal = _setup(tmp_path)
    before = _hash(src)
    with (src / "core.dll").open("rb"):  # an open file: the folder can't be renamed
        result = _move(src, dst, journal)
    assert result.outcome == "in_use"
    assert not dst.exists() and not mover.is_link(src) and _hash(src) == before
    assert journal.entries == {}


def test_link_that_cannot_be_made_puts_the_folder_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src, dst, journal = _setup(tmp_path)
    before = _hash(src)

    def no_link(link: Path, target: Path) -> None:
        raise OSError("no")

    monkeypatch.setattr(mover, "_make_junction", no_link)
    result = _move(src, dst, journal)
    assert result.outcome == "refused"
    assert not mover.is_link(src) and _hash(src) == before and not dst.exists()
    assert journal.entries == {}


def test_old_files_that_will_not_delete_are_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src, dst, journal = _setup(tmp_path)
    monkeypatch.setattr(mover, "_delete_tree", lambda root: False)
    result = _move(src, dst, journal)
    assert result.outcome == "moved" and result.leftover.endswith("Tool.cryospace-old")
    assert mover.is_junction_to(src, dst)


@pytest.mark.parametrize("what", ["link", "missing", "root"])
def test_only_plain_folders_are_moved(tmp_path: Path, what: str) -> None:
    src, dst, journal = _setup(tmp_path)
    if what == "link":
        mover._make_junction(tmp_path / "alias", src)
        target = tmp_path / "alias"
    elif what == "missing":
        target = tmp_path / "nope"
    else:
        target = Path(tmp_path.anchor)
    assert _move(target, dst, journal).outcome == "refused"
    assert (src / "core.dll").is_file() and not dst.exists()


def test_second_move_of_the_same_folder_is_refused(tmp_path: Path) -> None:
    src, dst, journal = _setup(tmp_path)
    assert _move(src, dst, journal).ok
    assert _move(src, tmp_path / "third", journal).outcome == "refused"


# --- moving back -----------------------------------------------------------------------------


def test_move_back_restores_the_real_folder(tmp_path: Path) -> None:
    src, dst, journal = _setup(tmp_path)
    before = _hash(src)
    _move(src, dst, journal)
    (dst / "new.txt").write_text("written after the move", encoding="utf-8")
    result = _back(src, journal)
    assert result.outcome == "returned" and not result.leftover
    assert src.is_dir() and not mover.is_link(src)
    assert _hash(src) == {**before, "new.txt": _hash(src)["new.txt"]}
    assert not dst.exists() and not (tmp_path / "new" / "CryoSpace Moved" / "C").exists()
    assert Journal.load(journal.path).entries == {}


def test_move_back_needs_room_on_the_original_drive(tmp_path: Path) -> None:
    src, dst, journal = _setup(tmp_path)
    _move(src, dst, journal)
    assert _back(src, journal, free=lambda drive: 0).outcome == "no_space"
    assert mover.is_junction_to(src, dst) and (dst / "core.dll").is_file()
    entry = journal.get(src)
    assert entry is not None and entry.state == "moved"


def test_move_back_refuses_when_something_else_took_the_place(tmp_path: Path) -> None:
    src, dst, journal = _setup(tmp_path)
    _move(src, dst, journal)
    mover._remove_junction(src)
    src.mkdir()
    (src / "mine.txt").write_text("new", encoding="utf-8")
    assert _back(src, journal).outcome == "refused"
    assert (src / "mine.txt").is_file() and (dst / "core.dll").is_file()


def test_move_back_works_when_the_link_was_deleted(tmp_path: Path) -> None:
    src, dst, journal = _setup(tmp_path)
    before = _hash(src)
    _move(src, dst, journal)
    mover._remove_junction(src)
    assert _back(src, journal).outcome == "returned"
    assert _hash(src) == before and not dst.exists()


def test_move_back_of_something_never_moved(tmp_path: Path) -> None:
    src, _dst, journal = _setup(tmp_path)
    assert _back(src, journal).outcome == "refused"
    assert (src / "core.dll").is_file()


def test_move_back_in_use_keeps_the_link(tmp_path: Path) -> None:
    src, dst, journal = _setup(tmp_path)
    _move(src, dst, journal)
    running = {os.path.normcase(str(dst / "app.exe"))}
    assert _back(src, journal, running=running).outcome == "in_use"
    assert mover.is_junction_to(src, dst)


# --- after a crash ---------------------------------------------------------------------------


def _entry(src: Path, dst: Path, state: str) -> Entry:
    return Entry(str(src), str(dst), 1, state, NOW)


def test_recover_drops_a_half_made_copy(tmp_path: Path) -> None:
    src, dst, journal = _setup(tmp_path)
    dst.mkdir(parents=True)
    (dst / "half").write_bytes(b"x")
    journal.put(_entry(src, dst, "copying"))
    mover.recover(journal)
    assert not dst.exists() and (src / "core.dll").is_file() and journal.entries == {}


def test_recover_puts_back_a_folder_renamed_but_not_linked(tmp_path: Path) -> None:
    src, dst, journal = _setup(tmp_path)
    before = _hash(src)
    import shutil

    shutil.copytree(src, dst)
    os.rename(src, src.with_name("Tool.cryospace-old"))
    journal.put(_entry(src, dst, "swapping"))
    mover.recover(journal)
    assert _hash(src) == before and not mover.is_link(src)
    assert not dst.exists() and journal.entries == {}


def test_recover_finishes_a_move_that_was_already_linked(tmp_path: Path) -> None:
    src, dst, journal = _setup(tmp_path)
    before = _hash(src)
    import shutil

    shutil.copytree(src, dst)
    hold = src.with_name("Tool.cryospace-old")
    os.rename(src, hold)
    mover._make_junction(src, dst)
    journal.put(_entry(src, dst, "swapping"))
    mover.recover(journal)
    entry = journal.get(src)
    assert entry is not None and entry.state == "moved"
    assert not hold.exists() and _hash(src) == before


def test_recover_during_move_back_keeps_the_moved_copy(tmp_path: Path) -> None:
    src, dst, journal = _setup(tmp_path)
    _move(src, dst, journal)
    back = src.with_name("Tool.cryospace-back")
    back.mkdir()
    (back / "half").write_bytes(b"x")
    journal.put(_entry(src, dst, "returning"))
    mover.recover(journal)
    entry = journal.get(src)
    assert entry is not None and entry.state == "moved"
    assert not back.exists() and mover.is_junction_to(src, dst)


def test_recover_finishes_a_move_back_cut_between_unlink_and_rename(tmp_path: Path) -> None:
    src, dst, journal = _setup(tmp_path)
    before = _hash(src)
    _move(src, dst, journal)
    import shutil

    back = src.with_name("Tool.cryospace-back")
    shutil.copytree(dst, back)
    mover._remove_junction(src)
    journal.put(_entry(src, dst, "returning"))
    mover.recover(journal)
    assert _hash(src) == before and not mover.is_link(src)
    assert not dst.exists() and journal.entries == {}


# --- pieces ----------------------------------------------------------------------------------


def test_difference_spots_missing_extra_and_changed(tmp_path: Path) -> None:
    import shutil

    a = _program(tmp_path / "a")
    b = tmp_path / "b"
    shutil.copytree(a, b)
    assert mover.difference(a, b) is None
    (b / "extra.txt").write_bytes(b"x")
    assert mover.difference(a, b) == "extra files in the copy"
    (b / "extra.txt").unlink()
    (b / "res" / "strings.dat").unlink()
    assert "missing file" in (mover.difference(a, b) or "")


def test_delete_tree_removes_links_without_following_them(tmp_path: Path) -> None:
    keep = _program(tmp_path / "keep")
    doomed = _program(tmp_path / "doomed")
    mover._make_junction(doomed / "to-keep", keep)
    readonly = doomed / "ro.txt"
    readonly.write_bytes(b"x")
    os.chmod(readonly, 0o444)
    assert mover._delete_tree(doomed)
    assert not doomed.exists() and (keep / "core.dll").is_file()


def test_journal_survives_garbage(tmp_path: Path) -> None:
    path = tmp_path / "transfers.json"
    path.write_text("{not json", encoding="utf-8")
    assert Journal.load(path).entries == {}


def test_robocopy_is_started_from_system32_and_errors_are_raised(tmp_path: Path) -> None:
    copy_tree = real_copy_tree()
    src = _program(tmp_path / "a")

    class Copies(FakeRunner):  # stands in for robocopy: makes the folder like the real one
        def run(self, exe: str, args: Any, timeout: float) -> CommandResult:
            Path(args[1]).mkdir(parents=True, exist_ok=True)
            return super().run(exe, args, timeout)

    runner = Copies({"robocopy": CommandResult(1, "")})
    copy_tree(src, tmp_path / "b" / "c", runner)
    exe, args = runner.calls[0]
    assert Path(exe).name.lower() == "robocopy.exe" and Path(exe).parent.name.lower() == "system32"
    assert args[:2] == [str(src), str(tmp_path / "b" / "c")]
    assert "/E" in args and "/COPY:DAT" in args and "/XJ" in args
    with pytest.raises(mover.CopyError, match="robocopy 8"):
        copy_tree(src, tmp_path / "x", FakeRunner({"robocopy": CommandResult(8, "")}))
    # Without admin rights robocopy can report success having copied nothing.
    with pytest.raises(mover.CopyError, match="copied nothing"):
        copy_tree(src, tmp_path / "y", FakeRunner({"robocopy": CommandResult(0, "")}))


# --- files that change while the copy runs ---------------------------------------------------


def test_file_changed_during_the_copy_cancels_the_move(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src, dst, journal = _setup(tmp_path)
    _touch_after_compare(monkeypatch, lambda: (src / "core.dll").write_bytes(b"saved just now"))
    result = _move(src, dst, journal)
    assert result.outcome == "changed" and "core.dll" in result.detail
    assert not mover.is_link(src) and (src / "core.dll").read_bytes() == b"saved just now"
    assert not dst.exists() and not src.with_name("Tool.cryospace-old").exists()
    assert journal.entries == {}


def test_file_added_during_the_copy_cancels_the_move(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src, dst, journal = _setup(tmp_path)
    _touch_after_compare(monkeypatch, lambda: (src / "download.part").write_bytes(b"new"))
    result = _move(src, dst, journal)
    assert result.outcome == "changed"
    assert (src / "download.part").read_bytes() == b"new" and not dst.exists()


def test_folder_recreated_by_a_program_does_not_block_putting_it_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src, dst, journal = _setup(tmp_path)
    before = _hash(src)

    def program_recreates_it(original: Any, copy: Any) -> str:
        src.mkdir()  # e.g. a browser making its download folder again
        return "changed: something"

    monkeypatch.setattr(mover, "changed_since_copy", program_recreates_it)
    assert _move(src, dst, journal).outcome == "changed"
    assert _hash(src) == before and not src.with_name("Tool.cryospace-old").exists()


def test_move_back_waits_for_open_files(tmp_path: Path) -> None:
    src, dst, journal = _setup(tmp_path)
    before = _hash(src)
    _move(src, dst, journal)
    with (src / "core.dll").open("rb"):  # opened through the link
        result = _back(src, journal)
    assert result.outcome == "in_use"
    assert mover.is_junction_to(src, dst) and _hash(dst) == before
    assert not src.with_name("Tool.cryospace-back").exists()
    entry = journal.get(src)
    assert entry is not None and entry.state == "moved"
    assert _back(src, journal).outcome == "returned"  # fine once it is closed


def test_file_changed_during_the_copy_back_cancels_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src, dst, journal = _setup(tmp_path)
    _move(src, dst, journal)
    _touch_after_compare(monkeypatch, lambda: (dst / "core.dll").write_bytes(b"saved just now"))
    result = _back(src, journal)
    assert result.outcome == "changed"
    assert mover.is_junction_to(src, dst)
    assert (src / "core.dll").read_bytes() == b"saved just now"
    assert not dst.with_name("Tool.cryospace-old").exists()
    assert not src.with_name("Tool.cryospace-back").exists()


def test_recover_move_back_cut_after_the_copy_was_set_aside(tmp_path: Path) -> None:
    src, dst, journal = _setup(tmp_path)
    before = _hash(src)
    _move(src, dst, journal)
    import shutil

    back = src.with_name("Tool.cryospace-back")
    shutil.copytree(dst, back)
    mover._remove_junction(src)
    os.rename(dst, dst.with_name("Tool.cryospace-old"))
    journal.put(_entry(src, dst, "returning"))
    mover.recover(journal)
    assert _hash(src) == before and not mover.is_link(src)
    assert not dst.exists() and not dst.with_name("Tool.cryospace-old").exists()
    assert journal.entries == {}


def test_recover_after_a_finished_move_back_only_cleans_up(tmp_path: Path) -> None:
    src, dst, journal = _setup(tmp_path)
    before = _hash(src)
    _move(src, dst, journal)
    import shutil

    mover._remove_junction(src)
    held = dst.with_name("Tool.cryospace-old")
    os.rename(dst, held)
    shutil.copytree(held, src)
    journal.put(_entry(src, dst, "returning"))
    mover.recover(journal)
    assert _hash(src) == before and not held.exists() and journal.entries == {}


def test_recover_forgets_a_move_whose_copy_was_deleted(tmp_path: Path) -> None:
    src, dst, journal = _setup(tmp_path)
    _move(src, dst, journal)
    import shutil

    shutil.rmtree(dst)  # e.g. the program was uninstalled through the link
    mover.recover(journal)
    assert journal.entries == {} and not os.path.lexists(src)


def test_recover_keeps_a_move_whose_drive_is_just_not_there(tmp_path: Path) -> None:
    src, _dst, journal = _setup(tmp_path)
    journal.put(_entry(src, Path("Q:\\CryoSpace Moved\\C\\Tool"), "moved"))
    mover.recover(journal)
    assert journal.get(src) is not None and (src / "core.dll").is_file()


def test_recover_retries_deleting_old_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src, dst, journal = _setup(tmp_path)
    real = mover._delete_tree
    monkeypatch.setattr(mover, "_delete_tree", lambda root: False)  # still in use the first time
    assert _move(src, dst, journal).leftover
    monkeypatch.setattr(mover, "_delete_tree", real)
    hold = src.with_name("Tool.cryospace-old")
    assert hold.is_dir()
    mover.recover(journal)
    assert not hold.exists() and mover.is_junction_to(src, dst)
