# CryoSpace Phase 4: Transparent Compression and Full-Disk Protection Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:**
- Compress installed software and Steam games with Windows' built-in transparent compression (WOF).
- For games, pick the algorithm per machine by measured cold-read speed. "Faster" allows ≤ 5% slower loading; "smaller" allows ≤ 10%.
- Remember what was compressed, so it can be undone and its rebound margin known.
- Protect the system drive from filling up with three layers: a 1 GB emergency file, a daily user-level check, and an emergency mode.

**Architecture:**
- `wof.py`: per-file compress / decompress / query via `wofutil.dll` and `DeviceIoControl`, through ctypes.
- `compress/tree.py`: walks a folder with the phase-2 safety rules (no reparse points, folders held open) and compresses each file. It preserves timestamps and attributes.
- `compress/bench.py`: samples files into a temp copy on the same drive, compresses the copy with each algorithm, and times 8-thread unbuffered cold reads. It then picks the algorithm. This is a port of `spikes/AlgoBench`.
- `compress/state.py`: the record of compressed targets (JSON in `%LOCALAPPDATA%\CryoSpace`).
- `settings.py`: the mode (faster/smaller), per-item overrides, and the rebound-margin switch.
- `guard/`:
  - the emergency file
  - the safety line
  - the scheduled task: `schtasks`, user level, never `/RL HIGHEST`
  - the `_guard` check
  - emergency mode
- The CLI gains `compress`, `decompress`, `status`, `settings` and `emergency`. The checklist's `compress-software` row becomes executable.

**Tech Stack:** as before (stdlib + ctypes).

**Spec:** `docs/superpowers/specs/2026-11-11-cryospace-design.md`:
- §6: per-machine × per-game algorithm choice, the 5%/10% caps, skipping when < 3% predicted, re-check after compression, skip rules
- §6A: software scope, exclusions, faster = XPRESS16K, smaller = LZX unless > 1 s slower to open, per-item override
- §6B: rebound margin (can be switched off), reserved storage untouched, the 1 GB emergency file that is always on, daily/hourly user-level check, automatic action in user-writable folders only, admin folders only notified, emergency mode
- §7: never touch Windows system files or drivers; compression never changes content

## Global Constraints

- **Compression never changes file content.** Each task's tests compare SHA-256 before and after compressing and after decompressing.
- **Never compress:**
  - Windows itself (`GetSystemWindowsDirectoryW` and below)
  - drivers (`*.sys`)
  - anything the software exclusion list names (anti-cheat, security, GPU drivers, launchers, browsers and chat apps that update constantly)
  - a program whose executable is currently running
  - a game whose process is running, or that Steam is downloading or updating (manifest `StateFlags` ≠ 4)
- Low-benefit extensions are skipped per file: `.cab .msi .msp .zip .7z .rar .gz .xz .zst .lz4 .mp4 .mkv .webm .avi .mov .mp3 .ogg .opus .flac .jpg .jpeg .png .webp .bik .bk2 .usm`.
- A target must be on NTFS. Otherwise it is "not supported" and no file is touched.
- Files in use are skipped, as are read-only files. Read-only files are skipped, not stripped, so that file attributes stay exactly as they were. `ERROR_COMPRESSION_NOT_BENEFICIAL` counts as "kept as is".
- Timestamps (creation, modified, accessed) are restored after each file.
- Algorithms:

  | | faster | smaller |
  |---|---|---|
  | software | XPRESS16K | LZX, but XPRESS16K when the measured extra read time for the whole program is > 1 s |
  | games | bench XPRESS8K / XPRESS16K / LZX and pick the most saving within +5% cold-read time | the same within +10% |

  - XPRESS4K is never benched (spike: always slower than 8K).
  - A game whose predicted saving is < 3% is skipped.
  - After compressing a game, its sample is re-timed. If it is > cap + 2 points slower, the game is decompressed.
- Benchmarks run on copies in `<target drive>\.cryospace-bench-<random>` and are deleted afterwards, also on failure. They take at most 1 GiB of samples: files weighted by size, 64 MiB slices.
- State: `%LOCALAPPDATA%\CryoSpace\compressed.json`, one entry per target with these fields:
  - `key` (`game:<appid>` or `soft:<abs path>`)
  - `path`
  - `algo`
  - `original_bytes`
  - `compressed_bytes`
  - `time`

  Rebound margin = Σ(original − compressed). It is subtracted from free space in "还能再装几款", unless `settings.rebound_margin` is false.
- Emergency file: `%LOCALAPPDATA%\CryoSpace\emergency-space.bin`, 1 GiB, really allocated (not sparse).
  - It is created whenever free space > 1 GiB + 5 GB.
  - Only emergency mode deletes it.
  - It cannot be switched off.
- Safety line = rebound margin + 5 GB.
- Scheduled task `\CryoSpace\Daily`: `schtasks /Create /SC DAILY /ST 12:00 /TN "\CryoSpace\Daily" /TR "<exe> _guard" /F`. When free space is below the safety line, `_guard` also creates `\CryoSpace\Hourly` (`/SC HOURLY`); it deletes that task once free space is back above the line.
- `_guard` acts automatically only in user-writable folders:
  1. Re-compress grown entries under `%LOCALAPPDATA%\Programs`.
  2. Compress the least-recently-used programs there, using the newest `st_atime` of the program's `.exe` files, falling back to `st_mtime`.

  For admin folders it shows a Windows toast via PowerShell, "空间快满了，打开 CryoSpace 处理". It never deletes anything.
- Emergency mode (`cryospace emergency`; offered automatically in double-click mode when free < 1 GiB) runs these steps in order:
  1. delete the emergency file
  2. the safe-delete checklist (ticked; confirm with y)
  3. re-compress grown entries, then the least-recently-used software
  4. list system items and uninstall candidates for manual ticking
  5. re-create the emergency file

  It must work when nothing can be written: no reports, and settings fall back to defaults.
- Real-machine checks (memory rule):
  - Compression only on **copies**: games and programs are copied with timestamps to a sandbox, the copies are compressed, then hashes are compared and the copies deleted.
  - The scheduled task **may** be created for real and must be deleted afterwards.
  - No real compression of the user's files.
- Commits must NOT include a `Co-Authored-By: Claude` trailer.

## Review Focus

1. **A file in use or read-only during compression** → skipped, content and attributes unchanged. Test: `test_tree.py::test_in_use_and_readonly_skipped`.
2. **A non-NTFS target (exFAT USB)** → "not supported", nothing touched. Test: `test_wof.py::test_non_ntfs_rejected`. The filesystem name is injected.
3. **The bench is interrupted, or its sample copy fails** → the sandbox is removed and nothing is chosen. Test: `test_bench.py::test_sandbox_removed_on_error`.
4. **Low disk space during the bench** (the sample copy would not fit) → the bench is skipped and XPRESS16K used for software; a game is skipped. Test: `test_bench.py::test_not_enough_space_for_samples`.
5. **Emergency mode when `%LOCALAPPDATA%` is not writable** → it still runs, without saving. Test: `test_emergency.py::test_runs_when_nothing_writable`.

## Tasks

### Task 1: WOF per-file engine (`src/cryospace/wof.py`)
- `class Algo(Enum): XPRESS4K=0, LZX=1, XPRESS8K=2, XPRESS16K=3`
- `compress_file(path, algo) -> FileOutcome`, where `FileOutcome` is one of `COMPRESSED`, `NOT_BENEFICIAL`, `IN_USE`, `READ_ONLY`, `SKIPPED_EXT`, `ERROR`
- `decompress_file(path) -> bool`
- `file_algo(path) -> Algo | None`
- `filesystem(path) -> str`
- Implementation:
  - `WofSetFileDataLocation(handle, WOF_PROVIDER_FILE=2, &{ver=1, algo, flags=0}, size)`, on a handle opened with `GENERIC_READ`, share read and delete, `FILE_FLAG_BACKUP_SEMANTICS` and `OPEN_REPARSE_POINT`.
  - Decompress with `DeviceIoControl(FSCTL_DELETE_EXTERNAL_BACKING 0x90314)`.
  - Query with `WofIsExternalFile` and `WOF_FILE_PROVIDER_EXTERNAL_INFO_V1`.
  - Restore timestamps with `win32.set_times` (add the access time).
- Tests:
  - round-trip hash for each algo
  - allocated size drops
  - `file_algo` reports the algo
  - read-only and in-use files skipped
  - non-beneficial (random bytes) → `NOT_BENEFICIAL`
  - timestamps kept
  - non-ASCII and long paths
  - `test_non_ntfs_rejected` (inject the filesystem function)

### Task 2: Tree compressor (`src/cryospace/compress/tree.py`)
- `compress_tree(root, algo, *, protected=..., on_progress=None) -> TreeResult(before, after, files, compressed, kept, skipped_in_use, skipped_readonly, skipped_ext)`
- `decompress_tree(root) -> TreeResult`
- Walks like `clean/files.py`, holding folders open and never following reparse points. It refuses roots under Windows, and drivers.
- Tests:
  - folder round-trip hashes
  - result counts
  - junction not followed
  - low-benefit extensions skipped
  - `test_in_use_and_readonly_skipped`
  - Windows dir refused

### Task 3: Benchmark and algorithm choice (`src/cryospace/compress/bench.py`)
- `sample_files(root, cap=1 GiB, slice=64 MiB, seed) -> list[Sample]`
- `cold_read_seconds(paths, threads=8) -> float`, using `CreateFileW(FILE_FLAG_NO_BUFFERING)` and a sector-aligned `VirtualAlloc` buffer. The ctypes calls release the GIL.
- `bench(root, algos, workdir) -> dict[Algo, BenchResult(saving_ratio, slowdown)]`
- `choose_game_algo(results, cap) -> Algo | None`
- `choose_software_algo(mode, results, program_bytes) -> Algo`
- Tests:
  - sampling is deterministic and capped
  - `choose_*` truth tables (pure functions)
  - `test_sandbox_removed_on_error`
  - `test_not_enough_space_for_samples`
  - cold reads really bypass the cache: re-reading a just-written file unbuffered takes about the same time as the first read and is not near zero. This is a relative check on a 256 MB file, marked `slow`.

### Task 4: State and settings (`compress/state.py`, `settings.py`)
- `State.load()` / `save()`, `record(entry)`, `remove(key)`, `rebound_margin()`, `grown()`. "Grown" means current allocated > recorded compressed × 1.2 + 50 MB.
- `Settings(mode="faster", overrides={}, rebound_margin=True)`, with `load()`/`save()` and `mode_for(key)`. `load()` falls back to defaults when the file is unreadable.
- Tests: round-trip, corrupt file → defaults/empty, margin sum, grown detection.

### Task 5: Compression actions and commands
- `compress/software.py`: `compress_program(folder, settings, state)`, applying the §6A rules, the exclusions and the running-exe check (`EnumProcesses` + `QueryFullProcessImageNameW`).
- `compress/games.py`: `compress_game(game, settings, state)`, applying the §6 rules (bench → choose → compress → re-check → revert if over).
- The `compress-software` checklist action:
  - folders under `%LOCALAPPDATA%\Programs` need no admin
  - Program Files folders need admin, in the elevated part
  - its `PlanItem.paths` carry the program folders
  - the elevated child re-derives the list from its own exclusion rules and ignores the plan's paths, as phase 2 does for admin items
- CLI commands:
  - `cryospace compress (--software | --game APPID | --games) [--mode faster|smaller] [--dry-run]`
  - `cryospace decompress KEY|--all`
  - `cryospace status` (compressed targets, rebound margin, emergency file, scheduled task)
  - `cryospace settings [--mode …] [--override KEY=faster|smaller|never] [--rebound-margin on|off]`
- Scanner capacity: subtract the rebound margin when it is enabled.
- Tests: decisions with fakes; real compression only in `tmp_path`.

### Task 6: Full-disk protection (`src/cryospace/guard/`)
- `emergency.py`: `ensure_emergency_file(path, free) -> bool` and `release_emergency_file() -> int`
- `task.py`:
  - `install_daily(exe)`, `set_hourly(exe, on)`, `uninstall()` and `installed() -> dict`
  - All through `schtasks.exe` by absolute path, user level.
- `check.py`: `run_guard(env) -> GuardReport`, following the Global Constraints. The toast goes through PowerShell.
- The CLI gains `cryospace _guard` (hidden) and `cryospace protect on|off|status`.
- Tests: with fakes for schtasks, toast and free space; the emergency file is allocated (allocated ≈ 1 GiB); the margin and safety line.

### Task 7: Emergency mode
- `cryospace emergency`, plus the double-click offer when free < 1 GiB.
- Tests: the step order, `test_runs_when_nothing_writable`, and re-creating the emergency file.

### Task 8: Real-machine checks, exe, docs
- Copy test:
  - copy The Farmer Was Replaced (E:) and one program folder (for example VS Code or Notepad++) into a sandbox, keeping timestamps
  - run `compress_game` / `compress_program` on the copies
  - compare hashes against the originals, report the saving and the chosen algorithm, then decompress the copies, compare hashes again, and delete them
- Scheduled task:
  - create `\CryoSpace\Test` with `_guard`, run it once (`schtasks /Run`), confirm it ran, then delete it
  - verify that `schtasks /Query` no longer lists it
- Update the README (the compression section and status table), the tester guide, and spec §9B with the calls.
- Bump the version to 0.4.0 and rebuild the exe.
