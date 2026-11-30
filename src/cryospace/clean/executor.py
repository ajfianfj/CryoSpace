"""Run a clean plan, asking for administrator rights at most once."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import shutil
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cryospace.clean.actions import (
    Action,
    ActionResult,
    ExecEnv,
    Outcome,
    WinRegistry,
    action_for,
    steam_is_running,
)
from cryospace.clean.elevate import elevated_command, run_elevated
from cryospace.clean.plan import CleanPlan, PlanItem
from cryospace.model import ProcessCommandRunner, Text

__all__ = [
    "RunResult",
    "action_for",
    "elevated_command",
    "execute",
    "execute_elevated_part",
    "plan_digest",
    "run_plan",
]

Launcher = Callable[[Sequence[str]], "int | None"]

NO_RESULT = Text("管理员进程没有返回结果", "the administrator process returned no result")
NOT_AVAILABLE = Text("这个版本还不能执行", "not available in this version")


def _result_dict(r: ActionResult) -> dict[str, Any]:
    return {
        "item_id": r.item_id,
        "outcome": r.outcome.value,
        "freed_bytes": r.freed_bytes,
        "message": {"zh": r.message.zh, "en": r.message.en} if r.message else None,
        "undo": r.undo,
    }


def _result_from(raw: dict[str, Any]) -> ActionResult:
    return ActionResult(
        item_id=raw["item_id"],
        outcome=Outcome(raw["outcome"]),
        freed_bytes=raw.get("freed_bytes"),
        message=Text(**raw["message"]) if raw.get("message") else None,
        undo=raw.get("undo"),
    )


def results_to_json(results: Sequence[ActionResult]) -> str:
    return json.dumps([_result_dict(r) for r in results], ensure_ascii=False, indent=2)


def results_from_json(text: str) -> list[ActionResult]:
    return [_result_from(r) for r in json.loads(text)]


@dataclass(frozen=True)
class RunResult:
    drive: str
    results: list[ActionResult]
    free_before: dict[str, int]
    free_after: dict[str, int]
    elevated_used: bool

    def freed_on(self, drive: str) -> int:
        return max(0, self.free_after.get(drive, 0) - self.free_before.get(drive, 0))

    def to_json(self) -> str:
        return json.dumps(
            {
                "drive": self.drive,
                "results": [_result_dict(r) for r in self.results],
                "free_before": self.free_before,
                "free_after": self.free_after,
                "elevated_used": self.elevated_used,
            },
            ensure_ascii=False,
            indent=2,
        )

    @staticmethod
    def from_json(text: str) -> RunResult:
        raw = json.loads(text)
        return RunResult(
            drive=raw["drive"],
            results=[_result_from(r) for r in raw["results"]],
            free_before={k: int(v) for k, v in raw["free_before"].items()},
            free_after={k: int(v) for k, v in raw["free_after"].items()},
            elevated_used=bool(raw["elevated_used"]),
        )


def execute(
    plan: CleanPlan, env: ExecEnv, only: Callable[[Action], bool] = lambda a: True
) -> list[ActionResult]:
    """Run plan items in order; one failure never stops the rest."""
    results: list[ActionResult] = []
    for item in plan.items:
        action = action_for(item.id)
        if action is None:
            results.append(ActionResult(item.id, Outcome.NOT_AVAILABLE, None, NOT_AVAILABLE))
            continue
        if not only(action):
            continue
        try:
            results.append(action.run(item, env))
        except Exception as exc:
            text = repr(exc)
            results.append(ActionResult(item.id, Outcome.FAILED, None, Text(text, text)))
    return results


def _needs_admin(item: PlanItem) -> bool:
    action = action_for(item.id)
    return action is not None and action.needs_admin


def _drives(plan: CleanPlan, env: ExecEnv) -> list[str]:
    return list(dict.fromkeys([plan.drive.upper(), env.system_drive.upper()]))


def execute_elevated_part(plan: CleanPlan, env: ExecEnv) -> list[ActionResult]:
    """What the elevated copy runs: ONLY the items that need admin. Everything else runs
    in the user's own unelevated process, so admin rights never touch user-writable
    folders."""
    return execute(plan, env, only=lambda a: a.needs_admin)


def plan_digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def run_plan(
    plan: CleanPlan, env: ExecEnv, launcher: Launcher = run_elevated, workdir: Path | None = None
) -> RunResult:
    drives = _drives(plan, env)
    before = {d: env.free_bytes(d) for d in drives}
    elevated_used = False

    if env.is_elevated or not any(_needs_admin(i) for i in plan.items):
        results = execute(plan, env)
    else:
        done = {r.item_id: r for r in execute(plan, env, only=lambda a: not a.needs_admin)}
        workdir = workdir or default_workdir()
        workdir.mkdir(parents=True, exist_ok=True)
        plan_file, result_file = workdir / "plan.json", workdir / "result.json"
        result_file.unlink(missing_ok=True)
        data = plan.to_json().encode("utf-8")
        plan_file.write_bytes(data)
        # The digest travels in the UAC command line, which can't be changed after the
        # prompt; the elevated copy refuses a plan file that was swapped in the meantime.
        code = launcher(["_execute-plan", str(plan_file), str(result_file), plan_digest(data)])
        admin_ids = {i.id for i in plan.items if _needs_admin(i)}
        if code is None:
            missing = ActionResult(
                "",
                Outcome.SKIPPED_NO_ADMIN,
                None,
                Text("没有获得管理员授权", "administrator permission was not given"),
            )
        else:
            elevated_used = True
            missing = ActionResult("", Outcome.FAILED, None, NO_RESULT)
            try:
                for r in results_from_json(result_file.read_text(encoding="utf-8")):
                    if r.item_id in admin_ids:
                        done[r.item_id] = r
            except (OSError, ValueError, KeyError, TypeError):
                pass
        results = [done.get(i.id) or dataclasses.replace(missing, item_id=i.id) for i in plan.items]

    after = {d: env.free_bytes(d) for d in drives}
    return RunResult(plan.drive, results, before, after, elevated_used)


def default_workdir() -> Path:
    import os

    base = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "CryoSpace" / "runs"
    return base / datetime.now(UTC).strftime("%Y%m%d-%H%M%S")


def env_for_plan(plan: CleanPlan, is_elevated: bool) -> ExecEnv:
    """The real execution environment for ``plan`` on this machine."""
    import os

    return ExecEnv(
        runner=ProcessCommandRunner(),
        is_elevated=is_elevated,
        now=datetime.now(UTC),
        steam_root=Path(plan.steam_root) if plan.steam_root else None,
        system_drive=os.environ.get("SYSTEMDRIVE", "C:")[:1].upper(),
        free_bytes=lambda d: shutil.disk_usage(f"{d}:\\").free,
        steam_running=steam_is_running,
        registry=WinRegistry(),
        profile=Path(plan.profile) if plan.profile else None,
    )
