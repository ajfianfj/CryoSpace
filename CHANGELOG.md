# Changelog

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
