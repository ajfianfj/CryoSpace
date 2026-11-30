"""CLI: clean, undo, the hidden elevated commands, and the double-click checklist."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import FakeRunner, MakeCtx, write_file
from test_actions import make_env, stems
from test_scanner import GB, FixedSource

from cryospace import cli
from cryospace.clean import executor, history
from cryospace.clean.actions import ActionResult, Outcome
from cryospace.clean.executor import results_from_json
from cryospace.clean.plan import CleanPlan, PlanItem
from cryospace.model import Category, CommandResult, ScanContext, ScanItem, Status, Text
from cryospace.scanner import DriveSummary, Scanner, ScanReport


@dataclass
class CleanWorld:
    cache: Path
    history: Path
    runner: FakeRunner
    launches: list[list[str]]


def _mk(
    item_id: str,
    category: Category,
    checked: bool,
    permanent: bool = False,
    paths: tuple[str, ...] = (),
) -> ScanItem:
    return ScanItem(
        item_id,
        category,
        Text(f"标题-{item_id}", f"Title-{item_id}"),
        Text("e", "e"),
        GB,
        Status.MEASURED,
        checked,
        permanent,
        "C",
        paths=paths,
    )


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch, make_ctx: MakeCtx, tmp_path: Path) -> CleanWorld:
    cache = tmp_path / "Local" / "pip" / "cache"
    write_file(cache / "a.whl", 5000)
    items = [
        _mk("pip-cache", Category.SAFE_DELETE, True, paths=(str(cache),)),
        _mk("shader-nvidia", Category.SHADER_CACHE, False, paths=(str(tmp_path / "nv"),)),
        _mk("hiberfil-reduced", Category.SYSTEM, False),
        _mk("restore-points", Category.SYSTEM, False, permanent=True),
        _mk("compress-software", Category.COMPRESSION, True),
    ]
    report = Scanner([FixedSource(*items)]).run_with_drive(
        make_ctx(drive="C"), DriveSummary("C", 238 * GB, 27 * GB, 0, 0)
    )
    ctx = make_ctx(drive="C", is_elevated=True)
    monkeypatch.setattr(ScanContext, "for_current_machine", staticmethod(lambda d: ctx))

    class FakeScanner:
        def run(self, ctx: ScanContext, progress: object = None) -> ScanReport:
            return report

    monkeypatch.setattr(Scanner, "create_default", staticmethod(lambda deep: FakeScanner()))
    monkeypatch.setattr(cli, "drive_exists", lambda d: True)
    runner = FakeRunner({"powercfg": CommandResult(0, ""), "powershell": CommandResult(0, "")})
    counter = iter(range(10**9, 10**12, 1_000_000))
    monkeypatch.setattr(
        cli,
        "env_for_plan",
        lambda plan, elevated: make_env(runner=runner, free_bytes=lambda d: next(counter)),
    )
    launches: list[list[str]] = []

    def launcher(args: Sequence[str]) -> int | None:
        launches.append(list(args))
        return 0

    monkeypatch.setattr(cli, "launcher", launcher)
    history_file = tmp_path / "history.jsonl"
    monkeypatch.setattr(cli, "history_path", lambda: history_file)
    monkeypatch.setattr(cli, "report_dir", lambda: tmp_path)
    monkeypatch.setattr(executor, "default_workdir", lambda: tmp_path / "run")
    return CleanWorld(cache, history_file, runner, launches)


def test_clean_dry_run_runs_nothing(world: CleanWorld, capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main(["clean", "--items", "pip-cache,hiberfil-reduced", "--dry-run", "--lang", "zh"])
    out = capsys.readouterr().out
    assert code == 0
    assert (world.cache / "a.whl").exists()
    assert world.runner.calls == []
    assert str(world.cache) in out
    assert "powercfg.exe /h /type reduced" in out


def test_defaults_never_include_shader_caches(
    world: CleanWorld, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["clean", "--defaults", "--dry-run", "--lang", "en"]) == 0
    out = capsys.readouterr().out
    assert "Title-pip-cache" in out
    assert "Title-shader-nvidia" not in out
    assert "Title-compress-software" not in out


def test_clean_permanent_without_yes_exits_1(
    world: CleanWorld, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["clean", "--items", "restore-points"]) == 1
    assert "--yes" in capsys.readouterr().err
    assert world.runner.calls == []


@pytest.mark.parametrize("item", ["nope", "compress-software"])
def test_clean_unknown_or_unavailable_item_exits_1(world: CleanWorld, item: str) -> None:
    assert cli.main(["clean", "--items", item]) == 1


def test_clean_needs_items_or_defaults(world: CleanWorld) -> None:
    assert cli.main(["clean"]) == 1


def test_clean_runs_plan_and_records_history(
    world: CleanWorld, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cli.main(["clean", "--items", "pip-cache,hiberfil-reduced", "--lang", "zh"])
    out = capsys.readouterr().out
    assert code == 0
    assert not (world.cache / "a.whl").exists()
    assert ("powercfg", ["/h", "/type", "reduced"]) in stems(world.runner.calls)
    assert "实际腾出" in out
    assert [e.item_id for e in history.undoable(world.history)] == ["hiberfil-reduced"]


def test_clean_failure_exits_2(world: CleanWorld) -> None:
    world.runner.results["powercfg"] = CommandResult(1, "boom")
    assert cli.main(["clean", "--items", "hiberfil-reduced"]) == 2


def test_double_click_flow_select_confirm_clean(
    world: CleanWorld,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    answers = iter(["", "y", ""])  # accept default ticks, type y, press Enter to exit
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    monkeypatch.setattr(cli, "default_lang", lambda: "zh")
    assert cli.main([]) == 0
    assert not (world.cache / "a.whl").exists()
    assert "清理结果" in capsys.readouterr().out
    assert list(tmp_path.glob("CryoSpace-*-结果.txt"))
    assert list(tmp_path.glob("CryoSpace-*.json"))


def test_double_click_quit_still_saves_report(
    world: CleanWorld, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    answers = iter(["q", ""])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    assert cli.main([]) == 0
    assert (world.cache / "a.whl").exists()
    assert len(list(tmp_path.glob("CryoSpace-*.txt"))) == 1


def test_double_click_cancel_at_confirm_cleans_nothing(
    world: CleanWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    answers = iter(["", "", ""])  # Enter at the confirm step must NOT start cleaning
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    assert cli.main([]) == 0
    assert (world.cache / "a.whl").exists()


def test_execute_plan_hidden_command_writes_result(world: CleanWorld, tmp_path: Path) -> None:
    plan = CleanPlan(
        "C",
        [PlanItem("hiberfil-reduced", Text("h", "h"), (), 0, False)],
        datetime.now(UTC),
        None,
        None,
    )
    plan_file, result_file = tmp_path / "plan.json", tmp_path / "result.json"
    plan.save(plan_file)
    digest = executor.plan_digest(plan_file.read_bytes())
    assert cli.main(["_execute-plan", str(plan_file), str(result_file), digest]) == 0
    [result] = results_from_json(result_file.read_text(encoding="utf-8"))
    assert result.item_id == "hiberfil-reduced"
    assert ("powercfg", ["/h", "/type", "reduced"]) in stems(world.runner.calls)


def _record_hibernation(world: CleanWorld) -> None:
    history.record(
        [
            ActionResult(
                "hiberfil-reduced", Outcome.DONE, 1, undo=["powercfg", "/h", "/type", "full"]
            )
        ],
        {"hiberfil-reduced": Text("缩小休眠文件", "Shrink hibernation")},
        world.history,
    )


def test_undo_command_runs_selected_entry(
    world: CleanWorld, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _record_hibernation(world)
    monkeypatch.setattr(cli, "is_admin", lambda: True)
    monkeypatch.setattr(cli, "undo_runner", lambda: world.runner)
    answers = iter(["1"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    assert cli.main(["undo", "--lang", "zh"]) == 0
    assert ("powercfg", ["/h", "/type", "full"]) in stems(world.runner.calls)
    assert history.undoable(world.history) == []
    assert "缩小休眠文件" in capsys.readouterr().out


def test_run_undo_hidden_command(world: CleanWorld, monkeypatch: pytest.MonkeyPatch) -> None:
    _record_hibernation(world)
    monkeypatch.setattr(cli, "undo_runner", lambda: world.runner)
    assert cli.main(["_run-undo", "hiberfil-reduced", str(world.history)]) == 0
    assert history.undoable(world.history) == []


def test_undo_with_nothing_to_undo(world: CleanWorld, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["undo", "--lang", "zh"]) == 0
    assert "没有可以撤销" in capsys.readouterr().out
