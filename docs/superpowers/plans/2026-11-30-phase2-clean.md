# CryoSpace Phase 2: Checklist Execution Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The user ticks items from the scan's checklist in the terminal. CryoSpace frees the ticked items safely, using one UAC prompt. It then shows how much it really freed and how many more games now fit. The two reversible system changes can be undone.

**Architecture:**
- Scan items now carry the absolute paths they measured.
- A `CleanPlan` is built from the ticked items and saved as JSON. An executor runs it, item by item, through `Action`s.
- `Action`s come in two kinds:
  - guarded file deletion, under the item's own roots only
  - official Windows commands: powercfg, compact, DISM, CIM, cleanmgr, the DeliveryOptimization cmdlet
- If any ticked item needs admin, the whole plan is re-run in an elevated copy of the program (`ShellExecuteExW` "runas"), which writes a result JSON back.
- Reversible actions are logged to a history file that `cryospace undo` reads.
- A terminal checklist (the user chose option A, 2026-11-30) drives it all in double-click mode.

**Tech Stack:** as phase 1 (Python ≥ 3.11, stdlib only, ctypes; pytest, ruff, mypy --strict).

**Spec:** `docs/superpowers/specs/2026-11-11-cryospace-design.md`, §4 (checklist, default ticks, game-content rule), §6B is NOT in scope, §7 (safety floor), §9 stage 2. Builds on `docs/superpowers/plans/2026-11-14-phase1-scan-engine-python.md`.

## Global Constraints

- **Shader caches are never removed automatically (user decision, 2026-11-30):** default ☐, excluded from `a` (tick all) and from `--defaults`; only an individual tick (or an explicit `--items shader-…`) selects them.
- Nothing is done unless the user ticked it. Default ticks follow spec §4. `Permanent` items require a second, explicit confirmation (typing `yes`, or passing `--yes` on the CLI).
- Files are deleted **only** under the roots recorded on the ticked item. Before deleting, each root passes `guard.check_root`:
  - it exists
  - it is a directory and not a reparse point
  - it is not a drive root
  - it has at least 3 path components
  - it is not inside any Steam library's `steamapps\common`
  - it is not the user profile folder itself
- Traversal never follows reparse points and never deletes the root itself.
- **Never delete or modify game content** (spec §4 iron rule). Steam download/shader leftovers are cleaned only when Steam is not running, and only when no manifest in that library is mid-download.
- System changes go only through official commands (spec §7), listed in the Task 2 table. No manual deletion inside `Windows.old` or `WinSxS`.
- A file counts as "old" only if **both** its modification time and its creation time are older than the cutoff. This is deferred review finding M-3, which must be fixed before any deletion. The rule is applied in `sizer.measure` too, so scan and clean agree.
- Items not executable in this phase are shown greyed out with "下一版本提供" / "coming in a later version" and cannot be ticked:
  - `compress-software` (stage 4)
  - `uninstall-*` (stage 3, needs the cloud-save check)
- One UAC prompt at most per clean. If the user declines it:
  - non-admin items still run
  - admin items are reported `SKIPPED_NO_ADMIN`
- If one item fails, the run continues with the next item.
- Commits must NOT include a `Co-Authored-By: Claude` trailer.
- Real-machine verification on the developer's PC uses `--dry-run`. The only real deletion done is inside a sandbox under `%TEMP%`, unless the user explicitly allows more.

## Review Focus

1. **Locked / in-use files** in Temp or caches: skipped and counted as skipped, no crash, the rest is deleted. Test: `test_files.py::test_locked_file_is_skipped`.
2. **A junction inside Temp pointing at user data**: neither followed nor deleted through, and the target is intact. Test: `test_files.py::test_junction_target_untouched`.
3. **An installer just unpacked old-dated files into Temp** (old mtime, new creation time): not deleted. Test: `test_files.py::test_new_birthtime_old_mtime_kept`.
4. **UAC declined or the elevated child crashes**: non-admin items done, admin items `SKIPPED_NO_ADMIN` / `FAILED`, and a summary is still shown. Test: `test_executor.py::test_uac_declined_runs_unelevated_items_only`.
5. **Steam running, or a paused download**: Steam leftovers skipped, with a reason. Test: `test_actions.py::test_steam_items_skipped_when_steam_running_or_downloading`.

## File Structure

```
src/cryospace/
  model.py            — ScanItem gains `paths: tuple[str, ...] = ()` and `min_age_hours: int = 0`
  sizer.py            — is_old(st, cutoff): mtime AND birthtime
  clean/
    __init__.py
    guard.py          — check_root(path, steam_libraries) -> str | None   (None = safe; else reason)
    files.py          — delete_old_files(root, cutoff, steam_libraries) -> DeleteResult
    actions.py        — Action protocol, ActionResult, Outcome, action_for(item_id) registry
    plan.py           — CleanPlan / PlanItem (JSON), build_plan(items, selected_ids)
    executor.py       — execute(plan, env) -> RunResult; run_plan(plan, launcher) handles elevation
    elevate.py        — run_elevated(args) -> int | None  (ShellExecuteExW runas, wait; None = declined)
    history.py        — append / list reversible actions; undo
  checklist.py        — terminal checklist: select(items, input, output) -> list[str] ; confirm ; summary render
  cli.py              — `clean`, `undo`, hidden `_execute-plan`; double-click flow
tests/ test_files.py, test_guard.py, test_actions.py, test_plan.py, test_executor.py, test_history.py, test_checklist.py, test_cli.py (extend)
```

---

### Task 1: Old-file rule, guard, and safe deletion

**Files:** Modify `sizer.py`, `model.py`, `sources/cache_rules.py`. Create `clean/__init__.py`, `clean/guard.py`, `clean/files.py`. Tests: `tests/test_files.py`, `tests/test_guard.py`, and extend `tests/test_sizer.py`.

**Interfaces — Produces:**
- `sizer.is_old(st: os.stat_result, cutoff: float) -> bool`. Uses `st.st_birthtime` when present (3.12+), else `st.st_ctime`, which is creation time on Windows. `measure` uses it.
- `ScanItem.paths` / `ScanItem.min_age_hours`. `CacheRuleSource` fills them with the absolute, expanded roots it measured, and with the rule's `min_age_hours`.
- `guard.check_root(path: Path, steam_libraries: Sequence[Path], profile: Path | None) -> str | None`. Reason strings: `"missing"`, `"not a directory"`, `"reparse point"`, `"drive root"`, `"too shallow"`, `"inside game folder"`, `"profile folder"`.
- `@dataclass DeleteResult(freed_bytes: int, deleted_files: int, skipped_files: int, refused: str | None)`.
- `files.delete_old_files(root: Path, cutoff: float | None, steam_libraries: Sequence[Path] = (), profile: Path | None = None) -> DeleteResult`:
  - On a guard refusal, sets `refused=reason` and touches nothing.
  - Otherwise walks bottom-up through the long-path prefix and skips reparse entries.
  - Deletes files where `cutoff is None or is_old(...)`, adding each file's allocated size to `freed_bytes`.
  - Counts `OSError` on unlink as `skipped_files`.
  - Removes subdirectories that end up empty, but never the root.

- [ ] **Step 1: Failing tests**
  - `test_sizer.py::test_min_age_uses_creation_time_too`: `os.utime` sets the mtime 3 days back, but the creation time is now, so the file is not counted.
  - `test_files.py`:
    - `test_deletes_old_files_keeps_new`
    - `test_new_birthtime_old_mtime_kept`
    - `test_junction_target_untouched`: a junction in the root points at `tmp/outside/keep.txt`; afterwards `keep.txt` still exists.
    - `test_root_itself_kept_and_empty_subdirs_removed`
    - `test_locked_file_is_skipped`: hold the file open with `msvcrt`/`open` and share-deny via `ctypes CreateFileW` with share mode 0; `skipped_files == 1` and the other files are deleted.
    - `test_freed_bytes_matches_measure`: equals `measure(root).bytes` taken beforehand when everything is old.
  - `test_guard.py`, one test per reason string, plus `test_normal_cache_dir_is_safe`.
- [ ] **Step 2: Run** `pytest tests/test_files.py tests/test_guard.py tests/test_sizer.py`. Expected: FAIL (`clean` is missing; the birthtime test fails).
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** Expected: PASS. Also run the full suite. The cache-rule tests that set an old mtime on a just-created file will now break, so give `conftest.write_file` an age by setting the creation time too: `SetFileTime` via ctypes in a `win32.set_times(path, created, modified)` helper.
- [ ] **Step 5: Commit** `feat: safe old-file deletion with root guard; old means mtime and creation time`

---

### Task 2: Actions for every executable item

**Files:** Create `clean/actions.py`, `clean/plan.py` (PlanItem only). Test: `tests/test_actions.py`.

**Interfaces — Produces:**
- `class Outcome(Enum)`: `DONE`, `PARTIAL`, `SKIPPED`, `SKIPPED_NO_ADMIN`, `FAILED`, `NOT_AVAILABLE`.
- `@dataclass ActionResult(item_id: str, outcome: Outcome, freed_bytes: int | None, message: Text | None = None, undo: list[str] | None = None)`. `undo` is the argv that reverses it.
- `@dataclass PlanItem` — create `clean/plan.py` in this task with just `PlanItem` (full signature in Task 3); Task 3 adds the rest of that file.
- `class Action(Protocol)`:
  - `needs_admin: bool`
  - `def run(self, item: PlanItem, env: ExecEnv) -> ActionResult`
- `@dataclass ExecEnv(runner: CommandRunner, is_elevated: bool, now: datetime, steam_root: Path | None, system_drive: str, free_bytes: Callable[[str], int], steam_running: Callable[[], bool])`
- `def action_for(item_id: str) -> Action | None`. `None` means not executable in this phase. Ids with a `-<drive>` suffix map by prefix: `shader-steam-e` maps to `shader-steam`.

| Item id(s) | Action | Admin | How | freed_bytes | Undo |
|---|---|---|---|---|---|
| `user-temp`, `crash-dumps`, `pip-cache`, `npm-cache`, `installer-leftovers`, `shader-nvidia`, `shader-amd`, `shader-d3d` | `FileCleanAction` | no | `delete_old_files` on each path; cutoff = `now - min_age_hours` (None if 0) | Σ freed | — |
| `windows-temp`, `wu-download` | `FileCleanAction` | yes | same | Σ freed | — |
| `steam-downloading-*`, `shader-steam-*` | `SteamFileCleanAction` | no | `SKIPPED` with message "Steam 正在运行，请先退出 Steam" if `steam_running()`; `SKIPPED` "有下载进行中或已暂停" if any `appmanifest_*.acf` in that library has `StateFlags` ≠ `4`; else as `FileCleanAction` | Σ freed | — |
| `delivery-opt` | `CommandAction` | yes | `powershell -NoProfile -Command Delete-DeliveryOptimizationCache -Force` | free-space delta | — |
| `hiberfil-reduced` | `CommandAction` | yes | `powercfg /h /type reduced` | free-space delta | `["powercfg", "/h", "/type", "full"]` |
| `compact-os` | `CommandAction` (timeout 3600 s) | yes | `compact /compactos:always` | free-space delta | `["compact", "/compactos:never"]` |
| `winsxs-cleanup` | `CommandAction` (timeout 3600 s) | yes | `DISM /Online /Cleanup-Image /StartComponentCleanup /ResetBase` | free-space delta | — (permanent) |
| `restore-points` | `CommandAction` | yes | PowerShell: delete every `Win32_ShadowCopy` on the system volume **except the newest** (`Get-CimInstance Win32_ShadowCopy \| ? VolumeName -eq (Get-CimInstance Win32_Volume -Filter "DriveLetter='C:'").DeviceID \| sort InstallDate \| select -SkipLast 1 \| Remove-CimInstance`, with the drive letter from `system_drive`) | free-space delta | — (permanent) |
| `windows-old` | `WindowsOldAction` | yes | set `HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\VolumeCaches\Previous Installations\StateFlags0042 = 2` (DWORD, via `winreg`), run `cleanmgr /sagerun:42` (timeout 3600 s), always delete the value afterwards; `FAILED` if `<sysdrive>\Windows.old` still exists | free-space delta | — (permanent) |
| `compress-software`, `uninstall-*` | none (`action_for` → `None`) | — | — | — | — |

- Common rules for every action:
  - A command with a non-zero exit code or a timeout gives `FAILED`, carrying the first stdout line as the message.
  - An admin action run unelevated gives `SKIPPED_NO_ADMIN`. It is never attempted.
  - The free-space delta is `max(0, after − before)` on the system drive.

- [ ] **Step 1: Failing tests** (FakeRunner and fake `ExecEnv`, temp folders; no real commands):
  - `test_file_action_deletes_under_item_paths_only`
  - `test_admin_action_unelevated_is_skipped_without_running`
  - `test_command_action_runs_exact_argv_and_reports_delta`: parametrised over the 5 command items, asserting the argv from the table.
  - `test_command_failure_and_timeout_are_failed`
  - `test_hibernation_and_compact_os_carry_undo`
  - `test_restore_points_script_keeps_newest_and_targets_system_drive`: the script contains `-SkipLast 1` and `DriveLetter='D:'` when `system_drive="D"`.
  - `test_windows_old_clears_registry_value_even_on_failure`: monkeypatch a `winreg` wrapper.
  - `test_steam_items_skipped_when_steam_running_or_downloading`
  - `test_suffixed_ids_map_to_base_action`
  - `test_not_available_items_have_no_action`
- [ ] **Step 2: Run.** Expected: FAIL. **Step 3: Implement.** `steam_running` default: `tasklist /FI "IMAGENAME eq steam.exe" /NH` output contains `steam.exe`. **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: clean actions for caches and official system commands`

---

### Task 3: Plan, executor, elevation

**Files:** Create `clean/plan.py`, `clean/executor.py`, `clean/elevate.py`. Test: `tests/test_plan.py`, `tests/test_executor.py`.

**Interfaces — Produces:**
- `@dataclass PlanItem(id: str, title: Text, paths: tuple[str, ...], min_age_hours: int, permanent: bool)`.
- `@dataclass CleanPlan(drive: str, items: list[PlanItem], created_at: datetime)`, with:
  - `to_json() -> str`
  - `CleanPlan.from_json(text) -> CleanPlan`
  - `save(path)`
- `build_plan(report: ScanReport, selected: Iterable[str]) -> CleanPlan`. Raises `ValueError` for unknown ids, or for ids with `action_for(id) is None`.
- `@dataclass RunResult(results: list[ActionResult], free_before: int, free_after: int, elevated_used: bool)`, with `to_json` / `from_json`.
- `execute(plan: CleanPlan, env: ExecEnv, only: Callable[[Action], bool] = lambda a: True) -> list[ActionResult]`. Items are run in plan order. An exception in an action becomes `FAILED` with `repr(exc)`.
- `elevate.run_elevated(args: Sequence[str]) -> int | None`:
  - Calls `ShellExecuteExW` with the verb `runas`, the file `sys.executable` (when frozen) or `sys.executable -m cryospace`, and `SEE_MASK_NOCLOSEPROCESS`.
  - Waits with `WaitForSingleObject` and returns the exit code.
  - Returns `None` if the user declined (`ERROR_CANCELLED` 1223).
- `run_plan(plan: CleanPlan, env: ExecEnv, launcher: Callable[[Sequence[str]], int | None] = elevate.run_elevated, workdir: Path) -> RunResult`, in this order:
  1. Record free space.
  2. If already elevated, or no item needs admin: `execute` everything in-process.
  3. Otherwise:
     - Save the plan to `workdir/plan.json`.
     - Call `launcher(["_execute-plan", plan.json, result.json])`.
     - If it is declined (`None`), run the non-admin items in-process and mark the admin items `SKIPPED_NO_ADMIN`.
     - If the result file is missing or invalid, mark the admin items `FAILED`, with "管理员进程没有返回结果".
     - Otherwise load the results.
  4. Record free space again and return.
- `workdir` = `%LOCALAPPDATA%\CryoSpace\runs\<timestamp>`.

- [ ] **Step 1: Failing tests**
  - `test_plan.py`:
    - `test_build_plan_uses_item_paths_and_rejects_unavailable_ids`
    - `test_plan_json_roundtrip`
  - `test_executor.py`:
    - `test_no_admin_items_runs_in_process_without_launcher`
    - `test_admin_items_use_launcher_once_and_read_results`: the fake launcher writes the result JSON.
    - `test_uac_declined_runs_unelevated_items_only`
    - `test_elevated_child_without_result_marks_admin_items_failed`
    - `test_action_exception_becomes_failed_and_run_continues`
- [ ] **Step 2: Run.** Expected: FAIL. **Step 3: Implement.** **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: clean plans with a single elevated run`

---

### Task 4: History and undo

**Files:** Create `clean/history.py`. Test: `tests/test_history.py`.

**Interfaces — Produces:**
- `history.record(results: Sequence[ActionResult], titles: Mapping[str, Text], path: Path | None = None) -> None`. Appends one JSON line per result that has `undo`: `{time, item_id, title, undo}`. The default path is `%LOCALAPPDATA%\CryoSpace\history.jsonl`.
- `history.undoable(path=None) -> list[HistoryEntry]`. Returns the newest entry per `item_id`, excluding entries already undone. Undo is recorded as `{time, item_id, undone: true}`.
- `history.undo(entry, runner, is_elevated, launcher) -> Outcome`. Elevated, it runs `entry.undo`. Unelevated, it uses `launcher(["_run-undo", item_id])`. On success it records the undone line.

- [ ] **Step 1: Failing tests**
  - `test_records_only_reversible_results`
  - `test_undoable_lists_newest_not_yet_undone`
  - `test_undo_runs_command_and_marks_undone`
  - `test_corrupt_history_lines_are_ignored`
- [ ] **Step 2–4.** Run: expected FAIL. Implement. Run: expected PASS.
- [ ] **Step 5: Commit** `feat: history of reversible changes and undo`

---

### Task 5: Terminal checklist

**Files:** Create `checklist.py`. Test: `tests/test_checklist.py`.

**Interfaces — Produces:**
- `select(report: ScanReport, lang: str, ask: Callable[[str], str], show: Callable[[str], None]) -> list[str] | None`. Returns the ticked ids, or `None` if the user quits.
  - It shows the numbered rows. Item ids are never shown to the user.
  - Each row shows:
    - the ☑/☐ marker
    - the title
    - the size text (same as `cli._size_text`)
    - `[永久]`
    - `[腾出的是 C 盘]`
    - for unavailable items, `（下一版本提供）` with a `—` marker
  - Above the rows: `已勾选可腾出 X → 还能再装 N 款`, recomputed with `estimate_capacity` over the ticked items only.
  - Starts from the default ticks.
  - Input accepts:
    - numbers separated by spaces or commas, which toggle those rows (unavailable rows are ignored, with a note)
    - `a`, which ticks every available item
    - `n`, which clears the ticks
    - Enter, which finishes; if nothing is ticked, it asks again
    - `q`, which quits
  - Invalid input gives a one-line hint and asks again.
- `confirm(items: list[ScanItem], lang, ask, show) -> bool`:
  - Lists what will be done.
  - If any item is permanent, lists those items under `以下项目永久无法撤销：` and requires the answer `yes`.
  - Otherwise `y`, `yes`, or Enter confirms.
- `render_result(run: RunResult, titles: Mapping[str, Text], average_game_bytes: int, lang) -> str` shows:
  - one line per item, with the outcome text and the freed size or reason
  - `实际腾出 X`, which is `free_after − free_before`, floored at 0
  - `还能再装 N 款大作`, computed from the actual freed space
  - `可以用 cryospace undo 撤销：…` when anything is undoable
- Outcome texts:

| Outcome | zh | en |
|---|---|---|
| `DONE` | 完成 | done |
| `PARTIAL` | 部分完成 | partly done |
| `SKIPPED` | 跳过 | skipped |
| `SKIPPED_NO_ADMIN` | 跳过（没有管理员授权） | skipped (no admin permission) |
| `FAILED` | 失败 | failed |
| `NOT_AVAILABLE` | 下一版本提供 | coming later |

- [ ] **Step 1: Failing tests**, using scripted `ask` and a captured `show`:
  - `test_starts_from_default_ticks`
  - `test_toggle_numbers_and_finish`
  - `test_unavailable_rows_cannot_be_ticked`
  - `test_tick_all_skips_shader_caches`
  - `test_live_total_updates`
  - `test_quit_returns_none`
  - `test_empty_selection_asks_again`
  - `test_permanent_needs_typed_yes`
  - `test_non_permanent_confirms_with_enter`
  - `test_result_render_shows_actual_freed_and_undo_hint`
- [ ] **Step 2–4.** Run: expected FAIL. Implement. Run: expected PASS.
- [ ] **Step 5: Commit** `feat: terminal checklist, confirmation and result summary`

---

### Task 6: CLI wiring, exe, real-machine check

**Files:** Modify `cli.py`, `README.md`, `README.zh-CN.md`, `packaging/测试说明.txt`. Test: extend `tests/test_cli.py`.

**Interfaces:**
- `cryospace clean [--drive X] [--lang] (--items ID[,ID…] | --defaults) [--dry-run] [--yes]`:
  - Scans, then builds the plan.
  - Permanent items without `--yes`: exit 1, with the message "包含永久项目，请加 --yes 确认".
  - `--dry-run` prints the plan: per item, its paths and command argv. It runs nothing.
  - Otherwise `run_plan`, then `render_result`, then `history.record`.
  - Exit codes: 0 when every item is `DONE`/`SKIPPED`, 2 when any item `FAILED`.
- `cryospace undo`: lists the undoable entries, numbered, and asks which one to undo.
- Hidden commands, not shown in `--help`:
  - `cryospace _execute-plan PLAN RESULT`: runs `execute` elevated and writes the RunResult JSON.
  - `cryospace _run-undo ITEM_ID`
- Double-click flow:
  1. scan, show the report
  2. `select`
  3. `confirm`
  4. `run_plan`
  5. `render_result`
  6. save the report and the result txt next to the exe
  7. wait for Enter
  - Quitting at any prompt still saves the scan report.

- [ ] **Step 1: Failing tests**:
  - `test_clean_dry_run_runs_nothing`
  - `test_defaults_never_include_shader_caches`
  - `test_clean_permanent_without_yes_exits_1`
  - `test_clean_unknown_or_unavailable_item_exits_1`
  - `test_clean_runs_plan_and_records_history`
  - `test_double_click_flow_select_confirm_clean`
  - `test_double_click_quit_still_saves_report`
  - `test_execute_plan_hidden_command_writes_result`
  - `test_undo_command_runs_selected_entry`
- [ ] **Step 2–4.** Run: expected FAIL. Implement. Run: expected PASS. Then `ruff check`, `ruff format --check`, `mypy src tests` and `pytest`, all clean.
- [ ] **Step 5: Real-machine check.**
  - Run `cryospace clean --defaults --dry-run --drive C` and confirm the listed paths match the scan.
  - Make a sandbox (`%TEMP%\cryo-sandbox` with old and new files) and run `delete_old_files` on it through a throwaway script.
  - Rebuild with `packaging\build.ps1`, then double-click the exe in a temp copy and quit at the checklist.
  - **Do not run a real clean of the developer's caches without asking the user.**
- [ ] **Step 6: Commit** `feat: cryospace clean and undo commands; checklist in double-click mode`
