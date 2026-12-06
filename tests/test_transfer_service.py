"""Moving as the app does it: checked again right before, records tidied, plain words."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from test_actions import item, make_env
from test_compress_targets import _hash, _program
from test_transfer_candidates import pc  # noqa: F401  (fixture)

from cryospace.clean.actions import ActionResult, Outcome, action_for
from cryospace.clean.executor import RunResult
from cryospace.compress.state import Entry as CompressEntry
from cryospace.compress.state import State
from cryospace.transfer import acl, candidates, mover, service
from cryospace.transfer.candidates import Places
from cryospace.transfer.mover import Journal, MoveResult

NOW = datetime(2026, 12, 6, tzinfo=UTC)
EVERYONE = "D:P(A;OICI;FA;;;WD)"


@pytest.fixture
def other_drive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Pretend ``tmp/other`` is another drive: destinations and roots land inside it."""
    base = tmp_path / "other"
    base.mkdir()

    def root_path(target: str, *, admin: bool = False) -> Path:
        return base / (mover.ADMIN_ROOT_NAME if admin else mover.ROOT_NAME)

    def destination(src: Path | str, target: str, *, admin: bool = False) -> Path:
        return root_path(target, admin=admin) / Path(src).name

    monkeypatch.setattr(service, "root_path", root_path)
    monkeypatch.setattr(mover, "destination", destination)
    monkeypatch.setattr(service, "usable_target", lambda src, target: target == "Q")
    return base


def _journal(tmp_path: Path) -> Journal:
    return Journal(tmp_path / "data" / "transfers.json")


# --- words -----------------------------------------------------------------------------------


def test_lines_say_what_happened_and_that_nothing_was_lost() -> None:
    src = Path("C:\\Apps\\Tool")
    assert (
        service.describe(MoveResult(src, "moved", 2_500_000_000), "zh") == "Tool：已搬走（2.5 G）"
    )
    assert service.describe(MoveResult(src, "returned"), "zh") == "Tool：已搬回来"
    busy = service.describe(MoveResult(src, "in_use"), "zh")
    assert busy.startswith("Tool：没有搬——里面有文件正在被使用")
    assert busy.endswith("文件都还在原来的地方，没有动。")
    left = service.describe(
        MoveResult(src, "moved", 1, leftover="C:\\Apps\\Tool.cryospace-old"), "zh"
    )
    assert "旧的一份没删干净" in left and "Tool.cryospace-old" in left
    why = service.describe(MoveResult(src, "refused"), "zh", candidates.SERVICE)
    assert "后台服务" in why
    assert "not moved" in service.describe(MoveResult(src, "no_space"), "en")


# --- moving out ------------------------------------------------------------------------------


def test_move_out_moves_and_forgets_the_compression_record(
    pc: Places,  # noqa: F811
    tmp_path: Path,
    other_drive: Path,
) -> None:
    src = _program(pc.windows.parent / "Data")
    before = _hash(src)
    state = State(tmp_path / "compressed.json")
    state.record(CompressEntry(f"folder:{src}", str(src), "XPRESS16K", 10, 5, NOW))
    state.record(CompressEntry("soft:C:\\Else", "C:\\Else", "XPRESS16K", 10, 5, NOW))
    state.save()
    journal = _journal(tmp_path)
    result, reason = service.move_out(
        src, "Q", pc, journal, services=[], state_path=tmp_path / "compressed.json"
    )
    assert result.outcome == "moved" and reason is None
    dst = other_drive / mover.ROOT_NAME / "Data"
    assert mover.is_junction_to(src, dst) and _hash(dst) == before
    assert list(State.load(tmp_path / "compressed.json").entries) == ["soft:C:\\Else"]


def test_move_out_checks_the_rules_again(
    pc: Places,  # noqa: F811
    tmp_path: Path,
    other_drive: Path,
) -> None:
    journal = _journal(tmp_path)
    result, reason = service.move_out(pc.windows, "Q", pc, journal, services=[])
    assert result.outcome == "refused" and reason == candidates.SYSTEM
    src = _program(pc.windows.parent / "Data")
    result, reason = service.move_out(src, "Z", pc, journal, services=[])
    assert result.outcome == "refused" and reason == service.BAD_TARGET
    assert not mover.is_link(src) and journal.entries == {}


def test_program_folders_only_move_with_admin_rights_into_the_admin_root(
    pc: Places,  # noqa: F811
    tmp_path: Path,
    other_drive: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tool = _program(pc.windows.parent / "Program Files" / "Tool")
    journal = _journal(tmp_path)
    result, reason = service.move_out(tool, "Q", pc, journal, services=[])
    assert result.outcome == "refused" and reason == service.ROOT_TAKEN
    assert not mover.is_link(tool)

    monkeypatch.setattr(service, "prepare_admin_root", lambda target: True)
    result, reason = service.move_out(tool, "Q", pc, journal, services=[], elevated=True)
    assert result.outcome == "moved"
    assert mover.is_junction_to(tool, other_drive / mover.ADMIN_ROOT_NAME / "Tool")


# --- the folders that hold moved things ------------------------------------------------------


def test_user_root_is_ready_when_it_can_be_made_or_written(other_drive: Path) -> None:
    assert service.user_root_ready("Q")  # can be made
    (other_drive / mover.ROOT_NAME).mkdir()
    assert service.user_root_ready("Q")  # exists and is writable
    assert list((other_drive / mover.ROOT_NAME).iterdir()) == []  # the probe left nothing


def test_user_root_is_not_ready_when_it_is_a_link(other_drive: Path, tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    mover._make_junction(other_drive / mover.ROOT_NAME, real)
    assert not service.user_root_ready("Q")
    assert not service.prepare_user_root("Q")


def test_prepared_user_root_lets_signed_in_users_write(other_drive: Path) -> None:
    assert service.prepare_user_root("Q")
    assert "(A;OICI;0x1301bf;;;AU)" in acl.dacl(other_drive / mover.ROOT_NAME)


def test_admin_root_made_by_someone_else_is_not_trusted(other_drive: Path) -> None:
    root = other_drive / mover.ADMIN_ROOT_NAME
    root.mkdir()  # made by an ordinary account before any program was moved
    if acl.owner(root) in (acl.ADMINS, acl.SYSTEM):
        pytest.skip("tests run as administrator: every folder is admin-owned")
    assert not service.prepare_admin_root("Q")


def test_new_admin_root_is_closed_to_ordinary_users(other_drive: Path) -> None:
    root = other_drive / mover.ADMIN_ROOT_NAME
    try:
        assert service.prepare_admin_root("Q")
        text = acl.dacl(root)
        assert acl.is_protected(text)
        assert "(A;OICI;FA;;;BA)" in text and "(A;OICI;0x1200a9;;;BU)" in text
        assert "AU" not in text and "WD" not in text
    finally:
        acl.set_dacl(root, EVERYONE)  # so the temp folder can be cleaned up


def test_admin_root_that_is_a_link_is_refused(other_drive: Path, tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    mover._make_junction(other_drive / mover.ADMIN_ROOT_NAME, real)
    assert not service.prepare_admin_root("Q")


def test_needs_admin_for_program_folders(pc: Places) -> None:  # noqa: F811
    assert service.needs_admin(pc.windows.parent / "Program Files" / "Tool", pc)
    data = pc.windows.parent / "Data"
    data.mkdir()
    assert not service.needs_admin(data, pc)


# --- moving back -----------------------------------------------------------------------------


def test_move_home_brings_it_back(
    pc: Places,  # noqa: F811
    tmp_path: Path,
    other_drive: Path,
) -> None:
    src = _program(pc.windows.parent / "Data")
    before = _hash(src)
    journal = _journal(tmp_path)
    service.move_out(src, "Q", pc, journal, services=[])
    assert [e.src for e in service.moved_entries(journal, src.drive[:1])] == [str(src)]
    assert service.moved_entries(journal, "Q") == []
    result, reason = service.move_home(src, pc, journal)
    assert result.outcome == "returned" and reason is None
    assert _hash(src) == before and not mover.is_link(src)


def test_move_home_ignores_a_journal_entry_that_points_elsewhere(
    pc: Places,  # noqa: F811
    tmp_path: Path,
    other_drive: Path,
) -> None:
    victim = pc.windows.parent / "Program Files" / "Victim"
    planted = _program(tmp_path / "planted")
    journal = _journal(tmp_path)
    journal.put(mover.Entry(str(victim), str(planted), 1, "moved", NOW))  # edited by hand
    result, reason = service.move_home(victim, pc, journal)
    assert result.outcome == "refused" and reason == service.NOT_OURS
    assert not victim.exists() and (planted / "core.dll").is_file()


def test_move_home_of_something_never_moved(pc: Places, tmp_path: Path) -> None:  # noqa: F811
    result, reason = service.move_home(pc.windows.parent / "Data", pc, _journal(tmp_path))
    assert result.outcome == "refused" and reason == service.NOT_OURS


# --- the elevated actions --------------------------------------------------------------------


def test_transfer_actions_need_admin() -> None:
    for name in ("transfer-root-e", "transfer-out-0", "transfer-back-0"):
        action = action_for(name)
        assert action is not None and action.needs_admin
        result = action.run(item(name, ("C:\\x", "E")), make_env(is_elevated=False))
        assert result.outcome is Outcome.SKIPPED_NO_ADMIN


def test_out_action_moves_by_its_own_rules(
    pc: Places,  # noqa: F811
    tmp_path: Path,
    other_drive: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    profile = tmp_path / "Users" / "me"
    tool = _program(pc.windows.parent / "Program Files" / "Tool")
    monkeypatch.setattr(Places, "here", staticmethod(lambda profile=None: pc))
    monkeypatch.setattr(service, "prepare_admin_root", lambda target: True)
    monkeypatch.setattr(candidates, "service_paths", lambda: [])
    env = make_env(profile=profile, is_elevated=True)
    action = action_for("transfer-out-0")
    assert action is not None
    result = action.run(item("transfer-out-0", (str(tool), "Q")), env)
    assert result.outcome is Outcome.DONE and result.freed_bytes
    assert result.message is not None and result.message.zh.startswith("Tool：已搬走")
    assert mover.is_junction_to(tool, other_drive / mover.ADMIN_ROOT_NAME / "Tool")
    journal = Journal.load(profile / "AppData" / "Local" / "CryoSpace" / "transfers.json")
    assert journal.get(tool) is not None

    refused = action.run(item("transfer-out-1", (str(pc.windows), "Q")), env)
    assert refused.outcome is Outcome.SKIPPED
    assert refused.message is not None and "Windows 自己要用" in refused.message.zh
    assert action.run(item("transfer-out-2", (str(tool),)), env).outcome is Outcome.FAILED

    back = action_for("transfer-back-0")
    assert back is not None
    returned = back.run(item("transfer-back-0", (str(tool),)), env)
    assert returned.outcome is Outcome.DONE and returned.freed_bytes is None
    assert not mover.is_link(tool) and (tool / "core.dll").is_file()


def test_root_action_only_takes_a_real_drive_letter(monkeypatch: pytest.MonkeyPatch) -> None:
    made: list[str] = []

    def prepare(target: str) -> bool:
        made.append(target)
        return True

    monkeypatch.setattr(service, "prepare_user_root", prepare)
    env = make_env(is_elevated=True)
    action = action_for("transfer-root-c")
    assert action is not None
    assert action.run(item("transfer-root-c"), env).outcome is Outcome.DONE and made == ["C"]
    for bad in ("transfer-root-", "transfer-root-cc", "transfer-root-1"):
        assert action.run(item(bad), env).outcome is Outcome.FAILED
    assert made == ["C"]


# --- from the window -------------------------------------------------------------------------


def _engine(monkeypatch: pytest.MonkeyPatch, pc: Places) -> Any:  # noqa: F811
    from cryospace.gui import engine

    monkeypatch.setattr(Places, "here", staticmethod(lambda profile=None: pc))
    monkeypatch.setattr(engine, "app_language", lambda: "zh")
    monkeypatch.setattr(candidates, "service_paths", lambda: [])
    return engine


def test_window_moves_user_folders_itself_and_asks_once_for_the_rest(
    pc: Places,  # noqa: F811
    other_drive: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _engine(monkeypatch, pc)
    data = _program(pc.windows.parent / "Data")
    tool = _program(pc.windows.parent / "Program Files" / "Tool")
    asked: list[list[Any]] = []

    def admin_plan(items: list[Any]) -> RunResult:
        asked.append(items)
        done = [ActionResult(i.id, Outcome.DONE, 5, service_text("Tool：已搬走")) for i in items]
        return RunResult("C", done, {}, {}, True)

    monkeypatch.setattr(engine, "_admin_plan", admin_plan)
    said: list[str] = []
    lines = engine._transfer_move([data, tool], "Q", said.append)
    assert len(asked) == 1
    assert [(i.id, i.paths) for i in asked[0]] == [("transfer-out-0", (str(tool), "Q"))]
    assert lines[0] == "Tool：已搬走" and lines[1].startswith("Data：已搬走")
    assert mover.is_junction_to(data, other_drive / mover.ROOT_NAME / "Data")
    assert "管理员授权" in said[0]


def service_text(zh: str) -> Any:
    from cryospace.model import Text

    return Text(zh, zh)


def test_window_asks_for_the_target_folder_when_the_drive_is_closed(
    pc: Places,  # noqa: F811
    other_drive: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _engine(monkeypatch, pc)
    data = _program(pc.windows.parent / "Data")
    monkeypatch.setattr(service, "user_root_ready", lambda target: False)
    asked: list[list[str]] = []

    def refused(items: list[Any]) -> RunResult:
        asked.append([i.id for i in items])
        none = [ActionResult(i.id, Outcome.SKIPPED_NO_ADMIN, None, engine.NO_ADMIN) for i in items]
        return RunResult("C", none, {}, {}, False)

    monkeypatch.setattr(engine, "_admin_plan", refused)
    lines = engine._transfer_move([data], "Q", lambda text: None)
    assert asked == [["transfer-root-q"]]
    assert lines == ["Data：没有搬——没有获得管理员授权"]
    assert not mover.is_link(data)

    def allowed(items: list[Any]) -> RunResult:
        return RunResult("C", [ActionResult(i.id, Outcome.DONE, None) for i in items], {}, {}, True)

    monkeypatch.setattr(engine, "_admin_plan", allowed)
    lines = engine._transfer_move([data], "Q", lambda text: None)
    assert lines[0].startswith("Data：已搬走") and mover.is_link(data)


def test_window_says_when_admin_permission_was_refused_for_a_program(
    pc: Places,  # noqa: F811
    other_drive: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _engine(monkeypatch, pc)
    tool = _program(pc.windows.parent / "Program Files" / "Tool")

    def refused(items: list[Any]) -> RunResult:
        none = [ActionResult(i.id, Outcome.SKIPPED_NO_ADMIN, None, engine.NO_ADMIN) for i in items]
        return RunResult("C", none, {}, {}, False)

    monkeypatch.setattr(engine, "_admin_plan", refused)
    assert engine._transfer_move([tool], "Q", lambda text: None) == [
        "Tool：没有搬——没有获得管理员授权"
    ]


def test_window_moves_back(
    pc: Places,  # noqa: F811
    other_drive: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _engine(monkeypatch, pc)
    data = _program(pc.windows.parent / "Data")
    engine._transfer_move([data], "Q", lambda text: None)
    assert [e.src for e in engine._transfer_moved(data.drive[:1])] == [str(data)]
    assert engine._transfer_back(data, lambda text: None) == "Data：已搬回来"
    assert not mover.is_link(data) and engine._transfer_moved(data.drive[:1]) == []


def test_targets_are_the_other_drives_most_room_first(monkeypatch: pytest.MonkeyPatch) -> None:
    from cryospace import win32, wof
    from cryospace.gui import engine

    monkeypatch.setattr(win32, "fixed_drives", lambda: ["C", "D", "E", "F"])
    monkeypatch.setattr(wof, "supported", lambda path: not str(path).startswith("D"))
    monkeypatch.setattr(engine, "_free", lambda drive: {"E": 60, "F": 250}[drive])
    assert engine._transfer_targets("C") == [("F", 250), ("E", 60)]
    monkeypatch.setattr(engine, "_free", lambda drive: {"C": 5, "E": 60}[drive])
    assert engine._transfer_targets("f") == [("E", 60), ("C", 5)]
