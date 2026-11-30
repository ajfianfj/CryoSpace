from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import write_file
from test_actions import make_env

from cryospace.clean import executor
from cryospace.clean.actions import ActionResult, ExecEnv, Outcome
from cryospace.clean.executor import RunResult, execute, run_plan
from cryospace.clean.plan import CleanPlan, PlanItem
from cryospace.model import CommandResult, Text

from conftest import FakeRunner  # isort: skip


def _plan(*items: PlanItem) -> CleanPlan:
    return CleanPlan("C", list(items), datetime(2026, 11, 30, tzinfo=UTC), None, None)


def _pip(tmp_path: Path) -> PlanItem:
    cache = tmp_path / "Local" / "pip" / "cache"
    write_file(cache / "x.whl", 4096)
    return PlanItem("pip-cache", Text("pip", "pip"), (str(cache),), 0, False)


HIB = PlanItem("hiberfil-reduced", Text("休眠", "hib"), (), 0, False)


def _free_env(**kw: object) -> ExecEnv:
    counter = iter(range(1_000, 10**9, 1_000))
    return make_env(free_bytes=lambda d: next(counter), **kw)


def _no_launch(args: Sequence[str]) -> int | None:
    raise AssertionError("launcher must not be used")


def test_no_admin_items_runs_in_process_without_launcher(tmp_path: Path) -> None:
    run = run_plan(_plan(_pip(tmp_path)), _free_env(is_elevated=False), _no_launch, tmp_path)
    assert [r.outcome for r in run.results] == [Outcome.DONE]
    assert not run.elevated_used
    assert run.free_after["C"] > run.free_before["C"]


def test_admin_items_use_launcher_once_and_read_results(tmp_path: Path) -> None:
    calls: list[list[str]] = []

    def launcher(args: Sequence[str]) -> int | None:
        calls.append(list(args))
        assert args[0] == "_execute-plan"
        plan = CleanPlan.from_json(Path(args[1]).read_text(encoding="utf-8"))
        results = [
            ActionResult(i.id, Outcome.DONE, 7, undo=None)
            for i in plan.items
            if i.id == "hiberfil-reduced"
        ]
        Path(args[2]).write_text(executor.results_to_json(results), encoding="utf-8")
        return 0

    run = run_plan(_plan(_pip(tmp_path), HIB), _free_env(is_elevated=False), launcher, tmp_path)
    assert len(calls) == 1
    assert run.elevated_used
    assert [(r.item_id, r.outcome) for r in run.results] == [
        ("pip-cache", Outcome.DONE),
        ("hiberfil-reduced", Outcome.DONE),
    ]


def test_uac_declined_runs_unelevated_items_only(tmp_path: Path) -> None:
    pip = _pip(tmp_path)
    run = run_plan(_plan(pip, HIB), _free_env(is_elevated=False), lambda a: None, tmp_path)
    outcomes = {r.item_id: r.outcome for r in run.results}
    assert outcomes == {"pip-cache": Outcome.DONE, "hiberfil-reduced": Outcome.SKIPPED_NO_ADMIN}
    assert not Path(pip.paths[0], "x.whl").exists()


def test_elevated_child_without_result_marks_admin_items_failed(tmp_path: Path) -> None:
    run = run_plan(_plan(_pip(tmp_path), HIB), _free_env(is_elevated=False), lambda a: 1, tmp_path)
    outcomes = {r.item_id: r for r in run.results}
    assert outcomes["hiberfil-reduced"].outcome is Outcome.FAILED
    assert outcomes["hiberfil-reduced"].message is not None
    assert outcomes["pip-cache"].outcome is Outcome.DONE


def test_already_elevated_runs_everything_in_process(tmp_path: Path) -> None:
    runner = FakeRunner({"powercfg": CommandResult(0, "")})
    run = run_plan(_plan(HIB), _free_env(is_elevated=True, runner=runner), _no_launch, tmp_path)
    assert run.results[0].outcome is Outcome.DONE
    assert run.results[0].undo is not None
    assert run.results[0].undo[1:] == ["/h", "/type", "full"]


def test_action_exception_becomes_failed_and_run_continues(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Boom:
        needs_admin = False

        def run(self, item: PlanItem, env: ExecEnv) -> ActionResult:
            raise RuntimeError("kaboom")

    real = executor.action_for
    monkeypatch.setattr(executor, "action_for", lambda i: Boom() if i == "npm-cache" else real(i))
    npm = PlanItem("npm-cache", Text("npm", "npm"), ("x",), 0, False)
    results = execute(_plan(npm, _pip(tmp_path)), _free_env())
    assert results[0].outcome is Outcome.FAILED
    assert results[0].message is not None and "kaboom" in results[0].message.en
    assert results[1].outcome is Outcome.DONE


def test_run_result_json_roundtrip() -> None:
    run = RunResult(
        "C",
        [ActionResult("a", Outcome.PARTIAL, 5, Text("中", "en"), ["x", "y"])],
        {"C": 1},
        {"C": 9},
        True,
    )
    assert RunResult.from_json(run.to_json()) == run


def test_elevated_command_line_quotes_paths() -> None:
    file, params = executor.elevated_command(["_execute-plan", r"C:\a b\plan.json", "r.json"])
    assert file.lower().endswith(".exe")
    assert '"C:\\a b\\plan.json"' in params
    assert "_execute-plan" in params


def test_results_json_is_plain(tmp_path: Path) -> None:
    text = executor.results_to_json([ActionResult("a", Outcome.DONE, 1)])
    assert json.loads(text)[0]["outcome"] == "done"
