# Move things to another drive ("转移") — design

Requested 2026-12-06: move whatever can be moved (programs, personal folders, other folders)
off a full drive onto another one. Someone who knows nothing about computers must understand
the page at a glance, and everything that can be moved must be among the choices.

## How a folder is moved

1. Copy it to `<target>:\CryoSpace Moved\<source drive letter>\<original path>` with robocopy
   (`/E /COPY:DATS /DCOPY:DAT`, started by absolute path), so contents, times, attributes and
   permissions come along. The top folder's permissions are then made explicit
   (`icacls /inheritance:d`) so they no longer depend on the new parent.
2. Verify: the same folders and files on both sides, and every file's SHA-256 equal.
3. Only then swap: rename the original aside (same drive, atomic; fails if anything inside is
   in use, and then nothing has changed), create a junction at the original path pointing to
   the copy, delete the renamed original. If the junction can't be made, the rename is undone.
4. A journal entry (`transfers.json` in the data folder) is written before step 1 and updated
   at each step, so an interrupted run can be put right (`recover`).

Windows and the program keep using the original path, so shortcuts, updates and uninstallers
keep working. "Move back" is the same in reverse: copy back next to the junction, verify,
replace the junction with the real folder, delete the copy.

Any failure before the swap leaves the original untouched and removes the partial copy.

## What is offered

For the drive being looked at:

- **Programs**: the system drive's program folders (Program Files, Program Files (x86),
  `%LOCALAPPDATA%\Programs`) or the drive's own Program Files folders.
- **Personal folders**: Desktop, Documents, Downloads, Pictures, Music, Videos, and every
  other folder directly inside the user folder (not AppData).
- **Other folders**: every folder directly on the drive, except Windows' own.
- **Added by the user**: any folder, picked several at a time.

Everything found is listed. What can't be moved is listed too, greyed, with the reason:

- running now; has a Windows service or driver inside (it may start before the other drive is
  ready); on the exclusion list (anti-cheat, security, drivers, Windows components);
- inside OneDrive (it syncs by its own rules); a Steam library (Steam has its own "move
  install folder", shown as a hint); contains links inside; a drive root; Windows, Program
  Files roots, ProgramData, the user folder itself, AppData; CryoSpace's own folders;
- not NTFS, or already moved.

Single files are not offered: they move with their folder.

## Rights

Folders the user can't rename (Program Files) go through the existing elevated plan, one UAC
prompt for all of them. The elevated copy accepts only a source that is one of the program
folders it finds itself, and builds the destination path itself from the target drive letter.
Everything else runs unelevated in the user's own process.

## Other effects

- A moved folder's compression record is dropped (the copy is stored uncompressed) and it no
  longer appears in the compression lists (they skip links).
- Tests never move real things: the mover's rename, junction and delete steps refuse paths
  outside the temp folder, and robocopy/icacls are replaced by a Python copy in tests. The real
  tools are exercised end-to-end on copies only.

## Page

Top: "把 C 盘的东西搬到 [E 盘（剩 120 G）]". Tabs: 可以搬的 / 已经搬走的 / 不能搬的. Rows are
ticked by the user (nothing pre-ticked), biggest first, with sizes. Bottom: what is ticked, how
much the source drive gains, whether the target has room, and one "开始转移" button.
