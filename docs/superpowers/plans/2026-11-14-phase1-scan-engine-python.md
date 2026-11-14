# CryoSpace Phase 1 (Python): Scan Engine Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A read-only `cryospace scan` command that tells the user, for a chosen drive, how much space each category of item could free, explains each item in Chinese/English, and computes "how many more big games would fit".

**Architecture:** Package `cryospace` (src layout). `scan.Scanner` runs a list of `ScanSource` callables against a `ScanContext` (drive, env paths, elevation flag, command runner, clock, Steam root, RAM) and returns a `ScanReport`. Windows API calls live in `cryospace/win32.py` (ctypes) behind small functions so everything else is testable with temp dirs and fakes. Rule data lives in JSON package resources. **Nothing in this phase deletes or modifies anything.**

**Tech Stack:** Python ≥ 3.11 (dev 3.14), stdlib only at runtime; pytest, ruff, mypy --strict for dev; GitHub Actions `windows-latest`.

**Spec:** `docs/superpowers/specs/2026-11-11-cryospace-design.md` (v2 + open-source pivot). Supersedes the C# plan `2026-11-14-phase1-scan-engine.md` — same behaviour, values and tests, translated.

## Global Constraints

- Read-only: nothing writes to user disks except `--json <file>` output.
- Works unelevated; admin-only measurements → `Status.NEEDS_ADMIN`, never 0, never crash.
- Categories / default-check: SAFE_DELETE ☑, SHADER_CACHE ☐, SYSTEM ☐, UNINSTALL ☐, COMPRESSION ☑ (estimate). GAME_CONTENT has no source yet.
- System items free the system drive; on another selected drive they are listed with `frees_other_drive`.
- Every item has zh + en title and explanation; permanent items `permanent=True`.
- Don't parse localized output when a locale-independent source exists; DISM parsed by position, fallback NOT_MEASURED.
- Average game size: mean of Steam games on drive if ≥ 3, else `60_000_000_000`.
- Uninstall candidates: LastPlayed ≥ 30 days ago or unknown.
- Software compression estimate ratio 0.45.
- Licence GPL-3.0. Commits must NOT include a `Co-Authored-By: Claude` trailer.
- Tests that touch the filesystem use pytest `tmp_path`.

## Review Focus

1. Access denied while sizing → PARTIAL / NEEDS_ADMIN, scan continues. `test_sizer.py::test_access_denied_reports_partial`, `test_system_sources.py::test_windows_old_unelevated_needs_admin`.
2. Junctions/symlinks never followed. `test_sizer.py::test_does_not_follow_junctions`.
3. Recent temp files not counted. `test_sizer.py::test_min_age_excludes_recent_files`.
4. No Steam → fallback average. `test_scanner.py::test_no_steam_uses_fallback_average`.
5. Command failure/timeout/garbage → NOT_MEASURED. `test_system_sources.py::test_command_fails_item_not_measured`.

## File Structure

```
pyproject.toml, LICENSE (GPL-3.0), README.md, .gitignore, .github/workflows/ci.yml
src/cryospace/
  __init__.py, __main__.py
  vdf.py                 — Valve KeyValues text parser
  steam.py               — SteamGame, find_steam_root, load_library_paths, load_games
  win32.py               — ctypes: allocated size, cluster size, is_admin, wof_is_external, disk usage, RAM
  model.py               — Text, Category, Status, ScanItem, ScanContext, CommandResult, CommandRunner
  sizer.py               — measure(root, min_age, now) -> SizeResult
  sources/cache_rules.py + data/cache_rules.json
  sources/system.py      — hibernation, windows_old, restore_points, component_store, compact_os
  sources/uninstall.py
  sources/software.py + data/software_exclusions.json
  scanner.py             — Scanner, ScanReport, DriveSummary, CategoryTotal, CapacityEstimate
  cli.py                 — argparse `scan`
tests/ — one test_*.py per module, fixtures/
```

## Tasks

Each task: write the listed tests → run, see FAIL → implement → run, see PASS → `ruff check`, `mypy` clean → commit.

1. **Scaffold + VDF** — `vdf.parse(text) -> dict[str, Any]` (nested dicts, case-insensitive lookup via `vdf.get(d, key)`; handles `//` comments, escaped quotes, unquoted tokens). Tests: nested blocks, escapes, comments, fixture `libraryfolders.vdf`. Commit `chore: python scaffold and VDF parser`.
2. **Steam** — `SteamGame(app_id, name, install_dir, size_on_disk, last_played: datetime|None, library)`; `find_steam_root()` (registry `HKCU\Software\Valve\Steam\SteamPath`), `load_library_paths(root)`, `load_games(root)` (LastPlayed from every `userdata/*/config/localconfig.vdf`, max). Tests on fixture Steam tree in tmp_path.
3. **Model + sizer** — as C# Task 3 interfaces, snake_case; `measure` uses `os.scandir`, skips entries with `FILE_ATTRIBUTE_REPARSE_POINT`, sums `win32.allocated_size(path)` (GetCompressedFileSizeW rounded up to cluster). Tests: nested files rounded to cluster, junction not followed (`mklink /J`), min_age, access denied (`icacls /deny`) → partial, missing root → 0.
4. **Cache rules** — rules table identical to C# Task 4; `{steamlib}` → one item per library; 0-byte rules omitted. Tests: as C# Task 4.
5. **System sources** — table identical to C# Task 5 (hibernation, windows_old, restore_points, component_store(deep), compact_os). Tests: as C# Task 5 with fake runner.
6. **Uninstall + software estimate** — as C# Task 6 and addendum.
7. **Scanner** — as C# Task 7 (capacity math, fallback, throwing source skipped).
8. **CLI + CI + README** — `cryospace scan [--drive X] [--lang zh|en] [--deep] [--json FILE]`, output format as C# Task 8; GitHub Actions workflow running ruff, mypy, pytest on windows-latest; README skeleton. Real run on C: and E:, paste zh output to user.
