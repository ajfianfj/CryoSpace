from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from conftest import NOW, FakeRunner, write_file

from cryospace.clean import actions
from cryospace.clean.actions import Action, ExecEnv, Outcome, action_for
from cryospace.clean.plan import PlanItem
from cryospace.model import CommandResult, Text


@dataclass
class FakeRegistry:
    values: dict[tuple[str, str], int] = field(default_factory=dict)
    log: list[str] = field(default_factory=list)
    subkey_names: list[str] = field(default_factory=list)

    def subkeys(self, key: str) -> list[str]:
        return self.subkey_names

    def set_dword(self, key: str, name: str, value: int) -> None:
        self.values[(key, name)] = value
        self.log.append(f"set {name}")

    def delete_value(self, key: str, name: str) -> None:
        self.values.pop((key, name), None)
        self.log.append(f"delete {name}")


def stems(calls: list[tuple[str, list[str]]]) -> list[tuple[str, list[str]]]:
    """Runner calls with the executable reduced to its name (tools use full paths)."""
    return [(Path(exe).stem.lower(), args) for exe, args in calls]


def _no_restore_point(number: int) -> bool:
    raise AssertionError("a test tried to remove a real restore point")


def _no_open(url: str) -> None:
    raise AssertionError(f"a test tried to open {url}")


def make_env(**overrides: Any) -> ExecEnv:
    free = iter([10_000, 15_000])
    values: dict[str, Any] = {
        "runner": FakeRunner(),
        "is_elevated": True,
        "now": NOW,
        "steam_root": None,
        "system_drive": "C",
        "free_bytes": lambda drive: next(free),
        "steam_running": lambda: False,
        "registry": FakeRegistry(),
        "profile": None,
        "sleep": lambda seconds: None,
        "open_url": _no_open,
        "remove_restore_point": _no_restore_point,
        "wait_user": lambda prompt: None,
    }
    values.update(overrides)
    return ExecEnv(**values)


def act(item_id: str) -> Action:
    action = action_for(item_id)
    assert action is not None, item_id
    return action


def item(item_id: str, paths: tuple[str, ...] = (), min_age_hours: int = 0) -> PlanItem:
    return PlanItem(item_id, Text("t", "t"), paths, min_age_hours, permanent=False)


def test_file_action_deletes_under_item_paths_only(tmp_path: Path) -> None:
    cache = tmp_path / "Local" / "pip" / "cache"
    inside = write_file(cache / "a.whl", 5000)
    outside = write_file(tmp_path / "Local" / "pip" / "keep.txt", 10)
    action = action_for("pip-cache")
    assert action is not None and not action.needs_admin
    result = action.run(item("pip-cache", (str(cache),)), make_env(is_elevated=False))
    assert result.outcome is Outcome.DONE
    assert result.freed_bytes and result.freed_bytes >= 5000
    assert not inside.exists() and outside.exists()


def test_file_action_respects_min_age(tmp_path: Path) -> None:
    from datetime import UTC, datetime, timedelta

    temp = tmp_path / "Local" / "Temp"
    new = write_file(temp / "new.tmp", 10, age=timedelta(0))
    env = make_env(now=datetime.now(UTC))
    act("user-temp").run(item("user-temp", (str(temp),), 24), env)
    assert new.exists()


def test_file_action_partial_when_files_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cryospace.clean.files import DeleteResult

    monkeypatch.setattr(actions, "delete_old_files", lambda *a, **k: DeleteResult(100, 1, 2, None))
    result = act("npm-cache").run(item("npm-cache", ("x",)), make_env())
    assert result.outcome is Outcome.PARTIAL
    assert result.freed_bytes == 100


def test_admin_action_unelevated_is_skipped_without_running(tmp_path: Path) -> None:
    runner = FakeRunner()
    for item_id in ("windows-temp", "hiberfil-reduced", "winsxs-cleanup", "windows-old"):
        action = action_for(item_id)
        assert action is not None and action.needs_admin, item_id
        result = action.run(
            item(item_id, (str(tmp_path),)), make_env(is_elevated=False, runner=runner)
        )
        assert result.outcome is Outcome.SKIPPED_NO_ADMIN
    assert runner.calls == []


COMMANDS = {
    "delivery-opt": (
        "powershell",
        ["-NoProfile", "-NonInteractive", "-Command", "Delete-DeliveryOptimizationCache -Force"],
    ),
    "hiberfil-reduced": ("powercfg", ["/h", "/type", "reduced"]),
    "compact-os": ("compact", ["/compactos:always"]),
    "winsxs-cleanup": (
        "dism",
        ["/Online", "/Cleanup-Image", "/StartComponentCleanup", "/ResetBase"],
    ),
}


@pytest.mark.parametrize("item_id", list(COMMANDS))
def test_command_action_runs_exact_argv_and_reports_delta(item_id: str) -> None:
    exe, args = COMMANDS[item_id]
    runner = FakeRunner({exe: CommandResult(0, "ok")})
    result = act(item_id).run(item(item_id), make_env(runner=runner))
    assert stems(runner.calls) == [(exe, args)]
    assert result.outcome is Outcome.DONE
    assert result.freed_bytes == 5_000


@pytest.mark.parametrize(
    "failure", [CommandResult(1, "Error: 87\r\nmore"), CommandResult(-1, "", timed_out=True)]
)
def test_command_failure_and_timeout_are_failed(failure: CommandResult) -> None:
    runner = FakeRunner({"powercfg": failure})
    result = act("hiberfil-reduced").run(item("hiberfil-reduced"), make_env(runner=runner))
    assert result.outcome is Outcome.FAILED
    assert result.undo is None
    if not failure.timed_out:
        assert result.message is not None and "Error: 87" in result.message.en


def test_hibernation_and_compact_os_carry_undo() -> None:
    runner = FakeRunner({"powercfg": CommandResult(0, ""), "compact": CommandResult(0, "")})
    hib = act("hiberfil-reduced").run(item("hiberfil-reduced"), make_env(runner=runner))
    cos = act("compact-os").run(item("compact-os"), make_env(runner=runner))
    assert hib.undo is not None and cos.undo is not None
    assert Path(hib.undo[0]).stem == "powercfg" and hib.undo[1:] == ["/h", "/type", "full"]
    assert Path(cos.undo[0]).stem == "compact" and cos.undo[1:] == ["/compactos:never"]


def test_windows_old_clears_registry_value_even_on_failure(tmp_path: Path) -> None:
    reg = FakeRegistry()
    sysdrive = tmp_path / "sys"
    (sysdrive / "Windows.old").mkdir(parents=True)
    runner = FakeRunner({"cleanmgr": CommandResult(0, "")})
    env = make_env(runner=runner, registry=reg)
    action = action_for("windows-old")
    assert isinstance(action, actions.WindowsOldAction)
    action.system_root = lambda env: sysdrive  # type: ignore[method-assign]
    result = action.run(item("windows-old"), env)
    assert stems(runner.calls) == [("cleanmgr", [f"/sagerun:{actions.SAGE_ID}"])]
    assert reg.log == [f"set {actions.STATE_FLAGS}", f"delete {actions.STATE_FLAGS}"]
    assert result.outcome is Outcome.FAILED  # folder still there


def test_windows_old_done_when_folder_gone(tmp_path: Path) -> None:
    runner = FakeRunner({"cleanmgr": CommandResult(0, "")})
    action = action_for("windows-old")
    assert isinstance(action, actions.WindowsOldAction)
    action.system_root = lambda env: tmp_path  # type: ignore[method-assign]
    assert action.run(item("windows-old"), make_env(runner=runner)).outcome is Outcome.DONE


def _steam_library(tmp_path: Path, state_flags: str = "4") -> tuple[Path, Path]:
    root = tmp_path / "Steam"
    (root / "steamapps").mkdir(parents=True)
    (root / "steamapps" / "appmanifest_1.acf").write_text(
        f'"AppState" {{ "appid" "1" "StateFlags" "{state_flags}" }}', encoding="utf-8"
    )
    leftover = write_file(root / "steamapps" / "downloading" / "1" / "chunk.bin", 1000)
    return root, leftover


@pytest.mark.parametrize(
    ("running", "flags", "deleted"),
    [(True, "4", False), (False, "1026", False), (False, "4", True)],
)
def test_steam_items_skipped_when_steam_running_or_downloading(
    tmp_path: Path, running: bool, flags: str, deleted: bool
) -> None:
    root, leftover = _steam_library(tmp_path, flags)
    env = make_env(steam_root=root, steam_running=lambda: running, is_elevated=False)
    plan_item = item("steam-downloading-c", (str(root / "steamapps" / "downloading"),))
    result = act("steam-downloading-c").run(plan_item, env)
    assert leftover.exists() is not deleted
    assert result.outcome is (Outcome.DONE if deleted else Outcome.SKIPPED)
    if not deleted:
        assert result.message is not None


def test_suffixed_ids_map_to_base_action() -> None:
    assert isinstance(action_for("shader-steam-e2"), actions.SteamFileCleanAction)
    assert isinstance(action_for("steam-downloading-c"), actions.SteamFileCleanAction)


@pytest.mark.parametrize("item_id", ["future-item", "uninstall-abc", "bogus"])
def test_not_available_items_have_no_action(item_id: str) -> None:
    assert action_for(item_id) is None


def test_every_cache_rule_has_an_action() -> None:
    from cryospace.sources.cache_rules import CacheRuleSource

    for rule in CacheRuleSource.load_default().rules:
        suffix = "-c" if rule.id.startswith(("steam-", "shader-steam")) else ""
        assert action_for(rule.id + suffix) is not None, rule.id
