# CryoSpace Phase 3: Steam Integration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Two things become possible.
- Uninstalling long-unplayed games from the checklist, but only through Steam's own uninstall dialog, and only after a cloud-save check.
- "装新游戏，帮我腾地方": the user gives a Steam game (store link, app id, or a size in GB). CryoSpace shows how much space is missing and which checklist items would close the gap.

**Architecture:**
- `steam_cloud.py` reads `userdata/<id>/<appid>/remotecache.vdf` to give a cloud-save status.
- `store.py` fetches `store.steampowered.com/api/appdetails` and parses the "Storage" requirement.
- `make_room.py` turns a size target into a gap, plus an ordered list of suggested items.
- An `UninstallAction` calls `steam://uninstall/<appid>`, waits for the user to finish in Steam, then checks that the app manifest is gone.
- The CLI gains `make-room`. Double-click mode gains a two-option menu.

**Tech Stack:** as before; `urllib.request` for the store (stdlib).

**Spec:** `docs/superpowers/specs/2026-11-11-cryospace-design.md` §4 ("装新游戏" entry, target = need × 1.1, uninstall category) and §7 (cloud-save check with three outcomes, red warning plus tick, backup option, never modify game files). Builds on phase 2.

## Global Constraints

- **CryoSpace never deletes game files itself.** Uninstalling always goes through Steam (`steam://uninstall/<appid>`). Steam shows its own confirmation, and the user clicks it there.
- Cloud status, from `remotecache.vdf` across every `userdata/<id>/<appid>/`:
  - **`SYNCED`**: at least one file entry, and every entry has `syncstate` `"1"`.
  - **`NONE`**: no remotecache, or no file entries.
  - **`UNKNOWN`**: anything else.

  Only `SYNCED` uninstalls without a warning. `NONE` and `UNKNOWN` show the red warning (spec §7), and the user must type `我了解存档可能丢失` (en: `I understand`). The user is also offered a backup of `userdata/<id>/<appid>` to `%USERPROFILE%\Documents\CryoSpace 存档备份\<游戏名>-<时间>`. The backup is a copy, never a move.
- Redownload estimate: `size / (100 Mbit/s)`, labelled "按 100 Mbps 估算" (my call; Steam keeps no reliable speed history).
- make-room:
  - target = required × 1.1, rounded up to 0.1 GB (spec §4)
  - gap = max(0, target − free on the chosen library drive)
- Suggestions only, never auto-ticked beyond the existing defaults. They are added in this order until the gap closes:
  1. default-ticked items
  2. other safe-delete items
  3. reversible system items (hibernation, CompactOS)
  4. permanent system items
  5. shader caches
  6. uninstall candidates, longest idle first

  Items on another drive are never counted.
- The store request has a 15 s timeout and the User-Agent `CryoSpace/<version>`, and sends no user data. When it fails or can't be parsed, the user is asked to type the GB.
- Game-content guidance (per-game DLC/language rules, spec §4) is **deferred**. The rules need per-game research to be correct, and wrong guidance is worse than none. It is recorded in the spec.
- Tests never uninstall or launch anything: `steam://` opening, the network and time are injected.
- Real-machine checks follow the memory rule: **read-only**. Never uninstall the user's games. Network reads of the public store API only.
- Commits must NOT include a `Co-Authored-By: Claude` trailer.

## Review Focus

1. **Steam not installed, or the game id not in any library** → clear message and no crash. Test: `test_uninstall.py::test_missing_manifest_or_no_steam`.
2. **The user closes Steam's dialog without uninstalling** → `SKIPPED` "没有卸载" and nothing claimed as freed. Test: `test_uninstall.py::test_user_cancelled_in_steam`.
3. **Store offline, rate-limited, or a requirement in MB or missing** → falls back to asking. Test: `test_store.py::test_parse_variants_and_failures`.
4. **Several Steam libraries on different drives** → make-room asks which drive (defaults to the drive with the most free space). Test: `test_make_room.py::test_chooses_drive`.
5. **Corrupt `remotecache.vdf`** → `UNKNOWN`, never `SYNCED`. Test: `test_steam_cloud.py::test_corrupt_is_unknown`.

## Tasks

### Task 1: Cloud-save status and richer uninstall items
- Create `src/cryospace/steam_cloud.py`:
  - `class CloudStatus(Enum): SYNCED, NONE, UNKNOWN`
  - `cloud_status(steam_root: Path, app_id: int) -> tuple[CloudStatus, int]`, where the int is the number of files
  - `save_folders(steam_root, app_id) -> list[Path]`
- `UninstallCandidateSource` items gain:
  - a caveat giving the cloud status and the redownload estimate
  - `paths = ()`. Uninstall never deletes paths itself.
- Tests (`tests/test_steam_cloud.py`): synced, one file unsynced, no file, corrupt, multiple users (any unknown → UNKNOWN), and the caveat text in the uninstall item.

### Task 2: Uninstall action and save backup
- Create `src/cryospace/clean/uninstall.py`.
- `UninstallAction`:
  - `needs_admin=False`
  - `run(item, env)` uses `env.open_url`, which is injectable. It defaults to `os.startfile`.
  - It then calls `env.wait_user(Text)`, injectable, which blocks until the user presses Enter.
  - `DONE` only if `appmanifest_<id>.acf` is gone; freed = the manifest's `SizeOnDisk`. Otherwise `SKIPPED` "没有卸载".
- `backup_saves(steam_root, app_id, name, dest_root) -> Path | None`: copies (`shutil.copytree`) every save folder.
- `action_for("uninstall-<id>")` returns `UninstallAction`.
- `ExecEnv` gains `open_url` and `wait_user`. These are only used in-process. Uninstall is never run elevated.
- Tests: uninstalled → DONE with the size; cancelled → SKIPPED; no Steam / no manifest → FAILED with a message; backup copies and leaves the originals; never touches `steamapps/common`.

### Task 3: Store requirement lookup
- Create `src/cryospace/store.py`:
  - `parse_app_id(text) -> int | None`. Accepts a bare id, `store.steampowered.com/app/<id>/...` or `steam://` URLs.
  - `parse_storage(html) -> int | None`. Accepts `Storage` / `Hard Drive` / `Hard Disk Space` / `Disk Space`, the units GB/MB/TB and decimals; takes the larger of minimum and recommended.
  - `fetch_requirement(app_id, opener=urllib) -> StoreInfo(name_zh, name_en, bytes) | None`
- Fixtures: the real Black Myth zh/en JSON (2358720, captured 2026-11-30), an MB example, and a missing example.
- Tests: the parse variants, a timeout or HTTP error giving None, and a non-JSON response giving None.

### Task 4: make-room planner
- Create `src/cryospace/make_room.py`:
  - `target_bytes(required) -> int`, which is ×1.1 rounded up to 0.1 GB
  - `choose_drive(libraries, free) -> str`
  - `plan_room(report, target) -> RoomPlan(gap, suggested_ids, enough: bool)`, following the order in Global Constraints
- Tests:
  - gap zero when it already fits
  - defaults alone are enough
  - needs system items
  - needs uninstall
  - not enough even with everything
  - other-drive items excluded
  - drive choice

### Task 5: CLI and double-click wiring
- `cryospace make-room GAME [--drive X] [--lang]`, where GAME is an id, a link, or a size such as `130G`:
  1. Shows the target, free space and gap.
  2. Opens the checklist with the suggested items pre-ticked, together with the defaults. The summary line also shows `还差 Y`.
  3. Confirms, cleans, and shows the result, ending with "现在可以安装了" / "还差 Y".
- The checklist `select()` gains `preselect: Iterable[str] | None` and `need_bytes: int | None`. The summary line becomes `已勾选可腾出 X，还差 Y` while a gap remains.
- Uninstall rows become available.
- `confirm()`:
  - for each uninstall item that is not `SYNCED`, shows the red warning and requires the typed phrase
  - offers the backup (y/n)
- Double-click mode:
  - After the scan, a menu: `1 一键瘦身   2 装新游戏，帮我腾地方   q 退出`.
  - Option 2 asks for a link, id or GB, then runs the make-room flow.
- Tests:
  - make-room with a size
  - with an id, using a fake fetch
  - fetch failure asking for GB
  - uninstall warning phrase required
  - backup offered
  - the menu routes
- Rebuild the exe at version 0.3.0. Update the README and the tester guide.
- Real-machine (read-only):
  - `make-room 2358720 --drive E` shows the target, gap and suggestions, then quit at the checklist
  - cloud status printed for the user's installed games

### Task 6: Spec note
- Spec §4/§9: record that game-content guidance is deferred (it needs per-game research), and the calls above (100 Mbps estimate, the suggestion order, the backup destination).
