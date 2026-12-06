# Changelog

## 0.8.0 — how much compressing each thing will be felt
- Every program, game and added folder in the compression lists carries a grade next to its name: low, some or high impact. The grade comes from a look at the names, sizes and dates of the files inside (never their contents), done in the background.
- High impact is spelled out in red under the row: which files (for example a virtual-machine disk with its size), what happens (a changed file is first turned back to full size: long stalls, that much free space needed at once, the saving gone), and the advice not to compress it. The summary line counts such items, and the checklist's compression row warns about them.
- Medium: games (said once above the games) and folders whose files are edited a lot. Low-impact folders still say when there is little to gain (mostly media, or contents that turn over quickly).
- A file counts as edited only if it changed at least a day after it was created, so freshly installed programs and fresh downloads are not mistaken for busy files.

## 0.7.0 — move things to another drive
- New page "Move to another drive": programs, the folders in your user folder (Downloads, Documents, Videos…), the folders directly on the drive, and any folder you add can be moved to another hard drive. A link stays where the folder was, so programs, shortcuts and updates keep working; "Move back" undoes it.
- Safe by order: copy, compare every file's SHA-256, and only then replace the original with the link. Before the swap the original is set aside (which fails if anything in it is open) and checked for changes made during the copy; if anything is off, everything is put back and the partial copy removed. An interrupted run is put right the next time the page opens.
- Everything found is listed. What can't be moved has its own tab with the reason: running, has a Windows service or driver, a Windows component / security / anti-cheat software, a launcher's game library, a Steam library (with how to move it in Steam), OneDrive, AppData, folders with symlinks or cloud files inside.
- Permissions travel with the folder: the copy gets the original's permissions as its own, so a private folder doesn't become readable by everyone on the other drive.
- Program Files, and target drives whose top level only administrators may write to, go through one admin prompt. Moved programs go under a folder only administrators can change.

## 0.6.0 — one row to compress a drive, and an icon
- Checklist: compression is one row, "compress everything on this drive". It covers the programs, Steam games and added folders on the drive you are looking at, and runs without admin rights except for the system drive's program folders. A button under it opens the do-not-compress list for that drive, where folders can be added too.
- Programs in another drive's own `Program Files` folders are found and compressed (no admin prompt).
- Estimates leave out whatever is on the do-not-compress list; the row says when games still need their benchmark, which takes a while.
- Each drive's checklist only offers what frees that drive (the system drive's programs no longer show up under other drives).
- The WeGame launcher is never compressed, like Steam and Epic.
- An ice-crystal icon for the app, its window and both executables (`scripts/make_icon.py` draws it).

## 0.5.0 — desktop app
- PySide6 desktop app:
  - home page with usage bar and "room for N more games"
  - checklist with live totals
  - confirmation that requires explicit ticks for anything permanent or risky
  - "make room for a new game"
  - compression page with per-item modes
  - settings, first-run setup, emergency mode, undo
- Light and dark themes follow Windows. Chinese and English.
- Compression and decompression work on up to 16 files at once (a 424 MB program folder: 95.6 s → 12.1 s); every folder stays locked until its files are done.
- The drive picker offers every local hard drive.
- Compression page: one-click compress of programs, Steam games and folders you add (several at once, with safety checks); a do-not-compress list instead of per-item drop-downs; decompressing makes room first when the drive is short and asks you to free space if it still can't.
- Release zip ships `CryoSpace.exe` (windowed) and `cryospace-cli.exe`. Background commands (`_guard`, the elevated helper) run without a window.
- Only one disk-changing task runs at a time, and the window can't be closed during one.
- Says when Steam isn't found, when the daily check couldn't be turned on, and that a new language applies after reopening.
- A crash in a background command goes to `%LOCALAPPDATA%\CryoSpace\crash.log` instead of an error box.

## 0.4.0 — compression and full-disk protection
- Transparent WOF compression of programs and Steam games:
  - each game is benchmarked on the user's own disk
  - "faster" allows at most 5% slower loading, "smaller" at most 10%
  - automatic revert if a game got slower
- Rebound margin, a 1 GB emergency space, an optional user-level daily check, emergency mode.
- Everything reversible with `cryospace decompress`.

## 0.3.x — Steam integration
- Uninstall through Steam's own dialog, after a Steam Cloud save check, with optional save backups.
- "Make room for a new game": Steam store lookup, 10% headroom, gap-driven suggestions.

## 0.2.0 — cleaning
- Run the checklist:
  - guarded deletion (folders locked, junctions never followed)
  - official Windows tools for system items
  - one UAC prompt, with a verified plan
  - undo for hibernation and CompactOS

## 0.1.0 — scanner
- Read-only scan of reclaimable space with plain-language explanations and "how many more games fit".
