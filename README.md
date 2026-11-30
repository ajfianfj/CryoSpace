# CryoSpace

**Fit more Steam games on a 256 GB SSD — without making anything slower.**

[![CI](https://github.com/OWNER/CryoSpace/actions/workflows/ci.yml/badge.svg)](https://github.com/OWNER/CryoSpace/actions/workflows/ci.yml)
![Windows](https://img.shields.io/badge/platform-Windows%2010%2F11-blue)
![Python](https://img.shields.io/badge/python-3.11%2B-blue)
![License](https://img.shields.io/badge/license-GPL--3.0-green)

[中文说明](README.zh-CN.md)

A typical untouched Windows install eats 70–100 GB, leaving room for exactly one modern AAA game on a 256 GB drive. CryoSpace finds the space you can safely get back, explains every item in plain words, and tells you what it means in the only unit that matters: **how many more games you can install**.

```text
> cryospace scan --drive C
Drive C: · Size 214.5 G, free 47.0 G

[Safe to delete] 11.3 G
  ☑ Your temporary files  5.2 G
  ☑ Python package cache (pip)  4.4 G
  ...
[Transparent compression] 8.6 G
  ☑ Compress installed software  8.6 G (estimate)

Default selection frees 19.8 G → room for 1 more big game
(Scan only: nothing was deleted or changed.)
```

## Status

| Stage | What | State |
|---|---|---|
| 1 | Read-only scanner + "how many more games" | ✅ done |
| 2 | Run the checklist (delete / system cleanup, with undo where possible) | ✅ done |
| 3 | Steam integration: cloud-save check, "make room for this game" | ✅ done |
| 4 | Transparent compression for games and software, full-disk protection | ✅ done |
| 5 | GUI, packaged `.exe` | planned |

## Why compression is safe here — real measurements

CryoSpace uses Windows' built-in transparent compression (WOF, the same thing `compact.exe` uses). Files stay where they are and open normally. We measured all four algorithms on real software and games (8-thread cold reads, NVMe):

| Software | Saved (XPRESS16K) | Load time |
|---|---|---|
| Microsoft Office | 56% | **16% faster** |
| VS Code | 54% | **17% faster** |
| Edge | 38% | **19% faster** |
| Windows Kits | 62% | **28% faster** |

Reading less from disk outweighs the decompression cost. LZX saves ~8 more points but is 24–59% slower, so CryoSpace never uses it where speed matters.

Honest caveat: most modern AAA games already compress their own assets (median saving for 40 GB+ games is ~7%), so for big games the space comes from cleanup, not compression. Full data: [docs/spikes/2026-11-14-algo-bench.md](docs/spikes/2026-11-14-algo-bench.md).

## How it differs from CompactGUI

[CompactGUI](https://github.com/IridiumIO/CompactGUI) is a great compression tool. CryoSpace is about **space for games**:

- A full checklist of reclaimable space (caches, shader caches, hibernation, Windows.old, WinSxS…), each item explained, nothing deleted without your tick.
- Converts freed space into "N more games".
- (Planned) picks the compression algorithm per machine by measuring load speed, and protects against a full disk.

## Compression and full-disk protection

- **Programs**: "faster" mode uses XPRESS16K; "smaller" uses LZX unless that would make the
  whole program take more than one extra second to read.
- **Games**: each game is benchmarked on *this* machine. A sample of its files is copied, each
  algorithm is tried on the copy, and 8-thread unbuffered reads are timed. CryoSpace picks the
  algorithm that saves most while loading at most 5% slower ("faster") or 10% ("smaller").
  Games predicted to save under 3% are skipped. After compressing, the game is re-timed and
  reverted automatically if it got slower.
- Never touched: Windows itself, drivers, anti-cheat, security software, browsers and chat apps
  that update constantly, running programs, games Steam is updating.
- **Full-disk protection**: a 1 GB emergency space that can't be switched off; a user-level
  daily check (hourly while space is low) that re-compresses updated programs and compresses
  the least-used ones in your own folders, and notifies you for the rest. It never deletes
  anything. When the disk is completely full, `cryospace emergency` frees space step by step.
- Everything is reversible: `cryospace decompress --all`.

## Usage

Requires Windows 10/11 and Python 3.11+.

```powershell
pip install git+https://github.com/OWNER/CryoSpace
cryospace scan                 # drive of your Steam library
cryospace scan --drive C --lang en
cryospace scan --deep          # also measure WinSxS (takes minutes, needs admin)
cryospace scan --json report.json
cryospace clean --defaults --dry-run   # show what the pre-ticked items would do
cryospace clean --items pip-cache,hiberfil-reduced
cryospace undo                 # revert hibernation / CompactOS changes
cryospace make-room https://store.steampowered.com/app/2358720/   # or an app id, or 130G
cryospace compress --software          # or --game 2358720, or --games
cryospace decompress --all
cryospace status                       # what's compressed, rebound margin, protection
cryospace settings --mode smaller      # --override game:70=never, --rebound-margin off
cryospace protect on                   # daily full-disk check
cryospace emergency                    # the disk is full
```

Double-clicking `CryoSpace.exe` scans C:, then shows a numbered checklist: type numbers to tick, Enter to clean. One UAC prompt covers every item that needs admin.

Output is UTF-8 when piped. In Windows PowerShell 5, run `[Console]::OutputEncoding = [Text.Encoding]::UTF8` first if you pipe it into other commands (PowerShell 7 and Windows Terminal need nothing).

Run from an administrator terminal to measure items such as restore points and `C:\Windows\Temp`.

## Safety rules

- The scanner is read-only; cleaning only touches what you ticked, and only old files inside the folders the scan measured (junctions are never followed).
- System items use official Windows tools only (powercfg, compact, DISM, Disk Cleanup).
- Shader caches are never part of "tick all".
- CryoSpace never deletes game files. Uninstalling always goes through Steam's own dialog, after a Steam Cloud save check (games without confirmed cloud saves need an explicit confirmation and can have their saves copied first).
- Anything permanent is labelled and never pre-selected.

## Development

```powershell
python -m venv .venv
.venv\Scripts\pip install -e ".[dev]"
.venv\Scripts\pytest
.venv\Scripts\ruff check src tests
.venv\Scripts\mypy src tests
```

Pure standard library at runtime; Windows APIs via `ctypes` in [`src/cryospace/win32.py`](src/cryospace/win32.py).

## License

GPL-3.0-or-later.
