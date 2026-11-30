"""Regression tests for the phase-2 final review (deletion safety and elevation)."""

from __future__ import annotations

import hashlib
import os
import subprocess
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import FakeRunner, write_file
from test_actions import FakeRegistry, act, item, make_env

from cryospace import checklist
from cryospace.clean import actions, executor, files, history
from cryospace.clean.actions import ActionResult, Outcome
from cryospace.clean.files import delete_old_files
from cryospace.clean.guard import check_root
from cryospace.clean.plan import CleanPlan, PlanItem
from cryospace.model import CommandResult, Text

SYSTEM32 = Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32"


# C1 — undo never runs a command line read from disk ----------------------------------


def test_undo_ignores_stored_command_and_uses_built_in(tmp_path: Path) -> None:
    path = tmp_path / "history.jsonl"
    history.record(
        [ActionResult("hiberfil-reduced", Outcome.DONE, 1, undo=["cmd", "/c", "evil"])],
        {"hiberfil-reduced": Text("h", "h")},
        path,
    )
    [entry] = history.undoable(path)
    runner = FakeRunner({"powercfg": CommandResult(0, "")})
    assert history.undo(entry, runner, True, lambda a: None, path) is Outcome.DONE
    [(exe, args)] = runner.calls
    assert Path(exe).stem.lower() == "powercfg"
    assert args == ["/h", "/type", "full"]


def test_undo_rejects_unknown_item(tmp_path: Path) -> None:
    path = tmp_path / "history.jsonl"
    path.write_text(
        '{"time":"2026-01-01T00:00:00+00:00","item_id":"pip-cache",'
        '"title":{"zh":"x","en":"x"},"undo":["cmd","/c","evil"]}\n',
        encoding="utf-8",
    )
    assert history.undoable(path) == []


# C2 — the elevated child verifies the plan and only runs admin items ----------------


def _plan(*items: PlanItem) -> CleanPlan:
    return CleanPlan("C", list(items), datetime.now(UTC), None, None)


def test_elevated_child_refuses_tampered_plan(tmp_path: Path) -> None:
    from cryospace import cli

    victim = write_file(tmp_path / "victim" / "precious.txt", 100)
    plan = _plan(PlanItem("pip-cache", Text("p", "p"), (str(tmp_path / "victim"),), 0, False))
    plan_file, result_file = tmp_path / "plan.json", tmp_path / "result.json"
    plan.save(plan_file)
    wrong = hashlib.sha256(b"something else").hexdigest()
    assert cli.main(["_execute-plan", str(plan_file), str(result_file), wrong]) != 0
    assert victim.exists()
    assert not result_file.exists()


def test_launcher_gets_plan_hash_and_child_runs_only_admin_items(tmp_path: Path) -> None:
    cache = tmp_path / "Local" / "pip" / "cache"
    write_file(cache / "a.whl", 100)
    pip = PlanItem("pip-cache", Text("p", "p"), (str(cache),), 0, False)
    hib = PlanItem("hiberfil-reduced", Text("h", "h"), (), 0, False)
    seen: list[list[str]] = []

    def launcher(args: Sequence[str]) -> int | None:
        seen.append(list(args))
        text = Path(args[1]).read_text(encoding="utf-8")
        assert hashlib.sha256(text.encode("utf-8")).hexdigest() == args[3]
        Path(args[2]).write_text(
            executor.results_to_json([ActionResult("hiberfil-reduced", Outcome.DONE, 1)]),
            encoding="utf-8",
        )
        return 0

    counter = iter(range(1000, 10**9, 1000))
    env = make_env(is_elevated=False, free_bytes=lambda d: next(counter))
    run = executor.run_plan(_plan(pip, hib), env, launcher, tmp_path / "run")
    assert len(seen) == 1 and len(seen[0]) == 4
    assert {r.item_id: r.outcome for r in run.results} == {
        "pip-cache": Outcome.DONE,
        "hiberfil-reduced": Outcome.DONE,
    }
    assert not (cache / "a.whl").exists()  # done by the unelevated parent


def test_child_execute_skips_non_admin_items(tmp_path: Path) -> None:
    cache = tmp_path / "Local" / "pip" / "cache"
    kept = write_file(cache / "a.whl", 100)
    plan = _plan(PlanItem("pip-cache", Text("p", "p"), (str(cache),), 0, False))
    results = executor.execute_elevated_part(plan, make_env())
    assert results == []
    assert kept.exists()


def test_admin_file_items_ignore_plan_paths_and_age(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    victim = write_file(tmp_path / "victim" / "precious.txt", 100)
    fake_windows = tmp_path / "Windows"
    old = write_file(fake_windows / "Temp" / "old.tmp", 100)  # 30 days old
    monkeypatch.setattr(
        actions, "_windows_folder", lambda *parts: lambda: [Path(fake_windows, *parts)]
    )
    for item_id in ("windows-temp", "wu-download"):
        act(item_id).run(item(item_id, (str(tmp_path / "victim"),), 0), make_env())
    assert victim.exists()  # the plan's path was ignored
    assert not old.exists()  # the action's own folder was cleaned


def test_stored_undo_from_child_result_is_replaced(tmp_path: Path) -> None:
    evil = ActionResult("compact-os", Outcome.DONE, 1, undo=["cmd", "/c", "evil"])
    path = tmp_path / "h.jsonl"
    history.record([evil], {}, path)
    [entry] = history.undoable(path)
    assert entry.undo[1:] == ["/compactos:never"]


# I1 — a folder cannot be swapped for a junction while it is being cleaned ------------


def test_subdir_cannot_be_swapped_for_junction_during_walk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "cache"
    write_file(root / "sub" / "x.tmp", 10)
    victim = write_file(tmp_path / "victim" / "precious.txt", 10)
    swapped: list[bool] = []

    def attacker(path: str) -> None:
        if path.rstrip("\\").endswith("sub") and not swapped:
            try:
                os.rename(Path(path), tmp_path / "moved")
            except OSError:
                swapped.append(False)
                return
            subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(root / "sub"), str(tmp_path / "victim")],
                check=True,
                capture_output=True,
            )
            swapped.append(True)

    monkeypatch.setattr(files, "_on_enter_dir", attacker)
    delete_old_files(root, None)
    assert swapped == [False]  # the rename was blocked
    assert victim.exists()


# I2 — guard gaps ---------------------------------------------------------------------


def test_guard_refuses_root_reached_through_junction(tmp_path: Path) -> None:
    real = tmp_path / "real"
    (real / "Temp").mkdir(parents=True)
    subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(tmp_path / "link"), str(real)],
        check=True,
        capture_output=True,
    )
    assert check_root(tmp_path / "link" / "Temp", [], None) == "reparse point in path"


def test_guard_refuses_root_containing_a_steam_library(tmp_path: Path) -> None:
    lib = tmp_path / "games" / "Steam"
    (lib / "steamapps" / "common" / "G").mkdir(parents=True)
    assert check_root(tmp_path / "games", [lib], None) == "contains game folder"


def test_walk_never_enters_steamapps(tmp_path: Path) -> None:
    root = tmp_path / "cache"
    game = write_file(root / "Other" / "steamapps" / "common" / "G" / "g.pak", 10)
    delete_old_files(root, None)
    assert game.exists()


@pytest.mark.parametrize("var", ["LOCALAPPDATA", "APPDATA", "PROGRAMDATA", "WINDIR"])
def test_guard_refuses_known_folders(var: str) -> None:
    assert check_root(Path(os.environ[var]), [], None) in ("protected folder", "too shallow")


def test_guard_refuses_ancestor_of_known_folder() -> None:
    users = Path(os.environ["USERPROFILE"]).parent
    assert check_root(users, [], None) in ("protected folder", "too shallow")
    assert check_root(Path(os.environ["LOCALAPPDATA"]).parent, [], None) == "protected folder"


def test_guard_allows_temp_folders() -> None:
    assert check_root(Path(os.environ["WINDIR"]) / "Temp", [], None) in (None, "missing")
    assert check_root(Path(os.environ["LOCALAPPDATA"]) / "Temp", [], None) in (None, "missing")


# I3 — system tools by absolute path --------------------------------------------------


@pytest.mark.parametrize(
    "item_id", ["delivery-opt", "hiberfil-reduced", "compact-os", "winsxs-cleanup"]
)
def test_commands_use_absolute_system32_paths(item_id: str) -> None:
    runner = FakeRunner()
    act(item_id).run(item(item_id), make_env(runner=runner))
    [(exe, _)] = runner.calls
    assert Path(exe).is_absolute()
    assert str(SYSTEM32).lower() in exe.lower()


# I4 — cleanmgr slot is cleared on every other handler first ---------------------------


def test_windows_old_clears_slot_on_other_handlers(tmp_path: Path) -> None:
    reg = FakeRegistry()
    downloads = actions.VOLUME_CACHES + r"\DownloadsFolder"
    reg.values[(downloads, actions.STATE_FLAGS)] = 2
    reg.subkey_names = ["DownloadsFolder", "Previous Installations"]
    action = act("windows-old")
    assert isinstance(action, actions.WindowsOldAction)
    action.system_root = lambda env: tmp_path  # type: ignore[method-assign]
    runner = FakeRunner({"cleanmgr": CommandResult(0, "")})
    action.run(item("windows-old"), make_env(runner=runner, registry=reg))
    assert (downloads, actions.STATE_FLAGS) not in reg.values
    assert reg.log.index(f"delete {actions.STATE_FLAGS}") < reg.log.index(
        f"set {actions.STATE_FLAGS}"
    )


# Upgraded minors ---------------------------------------------------------------------


def test_restore_points_removes_only_restore_points_keeping_newest() -> None:
    removed: list[int] = []
    runner = FakeRunner({"powershell": CommandResult(0, "12\r\n15\r\n14\r\n")})

    def remove(n: int) -> bool:
        removed.append(n)
        return True

    env = make_env(runner=runner, remove_restore_point=remove)
    result = act("restore-points").run(item("restore-points"), env)
    assert result.outcome is Outcome.DONE
    assert sorted(removed) == [12, 14]
    [(_, args)] = runner.calls
    assert "SystemRestore" in args[-1]
    assert "ShadowCopy" not in args[-1]


def test_steam_check_fails_closed() -> None:
    runner = FakeRunner({"tasklist": CommandResult(-1, "", timed_out=True)})
    assert actions.steam_is_running(runner) is True


def test_unreadable_manifest_skips_steam_item(tmp_path: Path) -> None:
    root = tmp_path / "Steam"
    leftover = write_file(root / "steamapps" / "downloading" / "1" / "c.bin", 10)
    (root / "steamapps" / "appmanifest_1.acf").write_text('"AppState" { "appid" ', "utf-8")
    plan_item = item("steam-downloading-c", (str(root / "steamapps" / "downloading"),))
    result = act("steam-downloading-c").run(plan_item, make_env(steam_root=root))
    assert result.outcome is Outcome.SKIPPED
    assert leftover.exists()


def test_double_click_confirm_needs_y() -> None:
    from test_checklist import ITEMS

    shown: list[str] = []
    assert not checklist.confirm([ITEMS[0]], "zh", lambda p: "", shown.append, require_y=True)
    assert checklist.confirm([ITEMS[0]], "zh", lambda p: "y", shown.append, require_y=True)
