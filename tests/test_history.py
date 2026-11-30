from collections.abc import Sequence
from pathlib import Path

from conftest import FakeRunner

from cryospace.clean import history
from cryospace.clean.actions import ActionResult, Outcome
from cryospace.model import CommandResult, Text

TITLES = {
    "hiberfil-reduced": Text("缩小休眠文件", "Shrink hibernation"),
    "compact-os": Text("压缩系统", "CompactOS"),
}


def _hib(undo: list[str] | None = None) -> ActionResult:
    return ActionResult(
        "hiberfil-reduced", Outcome.DONE, 1, undo=undo or ["powercfg", "/h", "/type", "full"]
    )


def test_records_only_reversible_results(tmp_path: Path) -> None:
    path = tmp_path / "history.jsonl"
    history.record([_hib(), ActionResult("pip-cache", Outcome.DONE, 5)], TITLES, path)
    entries = history.undoable(path)
    assert [e.item_id for e in entries] == ["hiberfil-reduced"]
    assert entries[0].title.zh == "缩小休眠文件"
    assert Path(entries[0].undo[0]).stem == "powercfg"
    assert entries[0].undo[1:] == ["/h", "/type", "full"]


def test_failed_results_are_not_recorded(tmp_path: Path) -> None:
    path = tmp_path / "history.jsonl"
    failed = ActionResult("compact-os", Outcome.FAILED, None, undo=["compact", "/compactos:never"])
    history.record([failed], TITLES, path)
    assert history.undoable(path) == []


def test_undoable_lists_newest_not_yet_undone(tmp_path: Path) -> None:
    path = tmp_path / "history.jsonl"
    history.record([_hib(["old"])], TITLES, path)
    history.record([_hib(["new"])], TITLES, path)
    history.record([ActionResult("compact-os", Outcome.DONE, 1, undo=["c"])], TITLES, path)
    history.mark_undone("compact-os", path)
    entries = history.undoable(path)
    assert [e.item_id for e in entries] == ["hiberfil-reduced"]


def test_undo_runs_command_and_marks_undone(tmp_path: Path) -> None:
    path = tmp_path / "history.jsonl"
    history.record([_hib()], TITLES, path)
    [entry] = history.undoable(path)
    runner = FakeRunner({"powercfg": CommandResult(0, "")})
    outcome = history.undo(entry, runner, is_elevated=True, launcher=_never, path=path)
    assert outcome is Outcome.DONE
    assert [(Path(e).stem, a) for e, a in runner.calls] == [("powercfg", ["/h", "/type", "full"])]
    assert history.undoable(path) == []


def test_undo_unelevated_uses_launcher(tmp_path: Path) -> None:
    path = tmp_path / "history.jsonl"
    history.record([_hib()], TITLES, path)
    [entry] = history.undoable(path)
    calls: list[list[str]] = []

    def launcher(args: Sequence[str]) -> int | None:
        calls.append(list(args))
        history.mark_undone("hiberfil-reduced", path)  # what the child does
        return 0

    outcome = history.undo(entry, FakeRunner(), is_elevated=False, launcher=launcher, path=path)
    assert outcome is Outcome.DONE
    assert calls == [["_run-undo", "hiberfil-reduced", str(path)]]


def test_undo_declined_or_failed(tmp_path: Path) -> None:
    path = tmp_path / "history.jsonl"
    history.record([_hib()], TITLES, path)
    [entry] = history.undoable(path)
    declined = history.undo(entry, FakeRunner(), False, lambda a: None, path)
    assert declined is Outcome.SKIPPED_NO_ADMIN
    failed = history.undo(entry, FakeRunner({"powercfg": CommandResult(1, "")}), True, _never, path)
    assert failed is Outcome.FAILED
    assert len(history.undoable(path)) == 1


def test_corrupt_history_lines_are_ignored(tmp_path: Path) -> None:
    path = tmp_path / "history.jsonl"
    history.record([_hib()], TITLES, path)
    with path.open("a", encoding="utf-8") as f:
        f.write("{not json\n\n[1,2]\n")
    assert len(history.undoable(path)) == 1


def test_missing_history_is_empty(tmp_path: Path) -> None:
    assert history.undoable(tmp_path / "none.jsonl") == []


def _never(args: Sequence[str]) -> int | None:
    raise AssertionError("launcher must not be used")
