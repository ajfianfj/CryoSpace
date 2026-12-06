# CryoSpace

**Fit more Steam games on a 256 GB SSD — without making anything slower.**

[![CI](https://github.com/ajfianfj/CryoSpace/actions/workflows/ci.yml/badge.svg)](https://github.com/ajfianfj/CryoSpace/actions/workflows/ci.yml)
![Windows](https://img.shields.io/badge/platform-Windows%2010%2F11-blue)
![Python](https://img.shields.io/badge/python-3.11%2B-blue)
![License](https://img.shields.io/badge/license-GPL--3.0-green)

[中文说明](README.zh-CN.md)

![CryoSpace demo](docs/images/demo.gif)

A typical untouched Windows install eats 70–100 GB, which leaves room for exactly one modern AAA game on a 256 GB drive.

CryoSpace finds the space you can safely get back and explains every item in plain words. Then it tells you what that means in the only unit that matters: **how many more games you can install**.

## Download

Grab the latest `CryoSpace-x.y.z.zip` from [Releases](https://github.com/ajfianfj/CryoSpace/releases), unzip it, and run `CryoSpace.exe`.

No installer and no account; nothing runs in the background unless you turn the daily check on.

> Windows SmartScreen may warn that the app is unrecognised, because it isn't code-signed yet: click **More info → Run anyway**.

## What it does

| | |
|---|---|
| ![Home](docs/images/home-en-light.png) | **See where your space went.** One bar for system, games, cleanable and free space, and one number: how many more big games fit after a safe clean-up. |
| ![Make room](docs/images/make-room-checklist-en-light.png) | **Install a new game? Make room for it.** Paste a Steam store link (or just type the size). CryoSpace looks up what the game needs, adds a 10% margin and pre-ticks only safe, undoable items; anything permanent is suggested, never ticked for you. |
| ![Checklist](docs/images/checklist-en-light.png) | **A checklist, not a black box.** Caches, update leftovers, shader caches, hibernation, restore points, Windows.old, WinSxS, idle Steam games. Every item explains what it is and what happens if you remove it. Nothing is touched unless you tick it. Compression is a single row: compress the programs, Steam games and added folders on this drive, with a button under it to choose what to leave alone. |
| ![Compress](docs/images/compress-en-light.png) | **One click compresses everything, benchmarked on your PC.** Programs, Steam games and any folders you add (several at once) are compressed transparently: they keep working exactly as before. Each game is timed on your own disk first, so loading never gets noticeably slower. Anything on the do-not-compress list is left alone. Each item shows how much compressing it will be felt (low, some or high impact); a high-impact one, such as a folder of virtual-machine disks, says in red why and what would happen. Decompressing makes room first if the drive is short, and tells you what to free up if it still can't. |
| ![Move](docs/images/transfer-en-light.png) | **Move things to another drive; nothing changes for you.** Programs, personal folders such as Downloads and Documents, and other folders on the drive can be moved to another hard drive. A link stays where the folder was, so programs open as before and files still show up in the same place. Every file is copied and its hash compared before the original is replaced by the link; if a file is in use or changes during the move, everything is put back. What can't be moved is listed with the reason, and anything moved can be moved back. |
| ![Result](docs/images/result-en-dark.png) | **The real result, measured.** Freed space is measured from the drive before and after, not estimated. Light and dark themes follow Windows. |

**"Make room for a new game"**:
- Paste a Steam store link (or type a size).
- CryoSpace looks up the game's requirement and adds 10% headroom.
- It shows how much is missing and pre-ticks only safe, reversible items. Anything permanent is only suggested.

## Why compression is safe here — real measurements

CryoSpace uses Windows' built-in transparent compression (WOF, the same thing `compact.exe` uses). Files stay where they are and open normally.

We measured all four algorithms on real software (8-thread cold reads, NVMe):

| Software | Saved (XPRESS16K) | Load time |
|---|---|---|
| Microsoft Office | 56% | **16% faster** |
| VS Code | 54% | **17% faster** |
| Edge | 38% | **19% faster** |
| Windows Kits | 62% | **28% faster** |

Reading less from disk outweighs the decompression cost. LZX saves about 8 points more but is 24–59% slower, so CryoSpace only uses it where your own benchmark says it's fine.

Honest caveat: most modern AAA games already compress their own assets (the median saving for 40 GB+ games is ~7%). For big games the space comes from cleanup, not compression. Full data: [docs/spikes/2026-11-14-algo-bench.md](docs/spikes/2026-11-14-algo-bench.md).

## How it works

- **Programs**: "Faster" mode uses XPRESS16K. "Smaller" mode uses LZX, unless that would make the whole program take more than one extra second to read.
- **Games**:
  - A size-weighted sample of the game's files is copied, and each algorithm is tried on the copy.
  - 8-thread unbuffered reads are timed for each algorithm.
  - CryoSpace picks the algorithm that saves the most while loading at most 5% slower ("faster") or 10% slower ("smaller").
  - Games predicted to save under 3% are skipped.
  - After compressing, the game is re-timed, and reverted automatically if it got slower.
- **Never touched**: Windows itself, drivers, anti-cheat, security software, browsers and chat apps that update constantly, running programs, and games Steam is updating.
- **Full-disk protection**:
  - A 1 GB emergency space that can't be switched off.
  - An optional, user-level daily check (hourly while space is low). It re-compresses programs that grew after an update, compresses the least-used ones in your own folders, and notifies you about the rest. It never deletes anything.
  - When the disk is completely full, emergency mode frees space step by step.

## Safety rules

- Scanning is read-only. Cleaning only touches what you ticked, and only old files inside the folders the scan measured. Junctions are never followed, and folders are locked while being cleaned.
- System items use official Windows tools only (powercfg, compact, DISM, the System Restore API, Disk Cleanup).
- **Nothing is ever deleted from a game.** Uninstalling always goes through Steam's own dialog, after a Steam Cloud save check. Games without confirmed cloud saves need an explicit tick and can have their saves copied first.
- Anything permanent is labelled, never pre-ticked, and needs a "can't be undone" confirmation. "Tick all" never includes shader caches or uninstalls.
- One UAC prompt at most per run. The elevated copy verifies the plan it was given and works out its own paths.

## Command line

Everything in the app is also available from `cryospace-cli.exe` (in the release zip) or after `pip install`:

```powershell
cryospace scan                          # what can be freed (changes nothing)
cryospace clean --defaults --dry-run    # show what the pre-ticked items would do
cryospace make-room https://store.steampowered.com/app/2358720/   # or an app id, or 130G
cryospace compress --software           # or --game 2358720, or --games
cryospace decompress --all
cryospace status                        # what's compressed, rebound margin, protection
cryospace protect on                    # daily full-disk check
cryospace emergency                     # the disk is full
```

## Build from source

```powershell
python -m venv .venv
.venv\Scripts\pip install -e ".[gui,dev]"
.venv\Scripts\pytest                     # 400+ tests; none touch your real files
.venv\Scripts\cryospace-gui              # run the app
powershell -File packaging\build.ps1     # build release\CryoSpace-x.y.z.zip
```

- The engine and CLI are pure standard library; Windows APIs go through `ctypes` (see [`src/cryospace/win32.py`](src/cryospace/win32.py) and [`src/cryospace/wof.py`](src/cryospace/wof.py)).
- The GUI is PySide6.
- The test suite refuses to compress, decompress or delete anything outside the temp folder, and never starts real system tools or UAC prompts.

## License

GPL-3.0-or-later.
