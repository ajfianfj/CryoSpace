# CryoSpace 阶段 1：扫描与解释引擎 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A read-only command-line scanner that tells the user, for a chosen drive, how much space each category of item could free (safe-delete caches, shader caches, system-level items, long-unplayed Steam games), explains each item in plain Chinese/English, and computes "how many more big games would fit" — i.e. everything the Steam Demo shows.

**Architecture:** `CryoSpace.Core` holds a `Scanner` that runs a set of `IScanSource`s against a `ScanContext` (target drive, environment paths, elevation flag, command runner) and returns a `ScanReport`. Sources are either rule-driven (a JSON list of known cache folders with explanations) or dedicated classes for system items that need Windows commands. A thin `CryoSpace.Cli` prints the report. **Nothing in this phase deletes or modifies anything.**

**Tech Stack:** C# / .NET 10 (`net10.0-windows`, SDK 10.0.404 already installed), xUnit. No NuGet packages in Core/Cli.

**Spec:** `docs/superpowers/specs/2026-11-11-cryospace-design.md` (v2) — implements §9 stage 1, using §3 (Demo = detect only), §4 (categories, default-check rules, non-C drive rule), §5 (sources), §8.

## Global Constraints

- **Read-only.** No source, test helper outside `.testtmp`, or CLI command may delete, move, compress, or write anything on the user's disks except the CLI's own JSON output when `--json <file>` is given.
- Works **unelevated**. Items that need admin to measure report `MeasureStatus.NeedsAdmin` (never `0`, never crash). Elevated runs measure them.
- Categories and default-check (spec §4): `SafeDelete` ☑, `ShaderCache` ☐, `System` ☐, `Uninstall` ☐, `Compression` ☑ (estimate only). (`GameContent` has no source in this phase; Windows reserved storage is not a cleanup item per spec §6B.)
- System-level items always free **C:**; when the selected drive is not C:, they are still listed with `FreesOtherDrive = true` (UI greys them out with "腾出的是 C 盘空间").
- Every item carries a Chinese and an English title and one-sentence explanation; permanent items carry `Permanent = true`.
- Do not parse localized command output where a locale-independent source exists (PowerShell CIM objects, file attributes, WOF query). Where parsing localized text is unavoidable (DISM component store), parse by line position and fall back to `NotMeasured`.
- "还能再装几款": average size of installed Steam games on the selected drive; if fewer than 3 games, 60 GB (`60L * 1_000_000_000`).
- Uninstall candidates: Steam games on the selected drive whose `LastPlayed` is ≥ 30 days ago or unknown〔plan-level call〕.
- Git commits must NOT include a `Co-Authored-By: Claude` trailer.
- Repo root `E:\项目\CryoSpace` (non-ASCII path). Integration tests use `E:\项目\CryoSpace\.testtmp\`.

## Review Focus

1. **Access denied while sizing** (unelevated run over `C:\Windows\Temp`, `Windows.old`) → item reports `NeedsAdmin` or `Partial`, scan continues. Test: `DirectorySizerTests.AccessDenied_ReportsPartial` (Task 3), `SystemSourcesTests.WindowsOld_Unelevated_NeedsAdmin` (Task 5).
2. **Junctions / symlinks** (e.g. `AppData\Local\Application Data` points to itself) → never followed, no double counting, no infinite loop. Test: `DirectorySizerTests.DoesNotFollowJunctions` (Task 3).
3. **Files in use or just created in Temp** → not counted as reclaimable (only files untouched for ≥ 24 h). Test: `DirectorySizerTests.MinAge_ExcludesRecentFiles` (Task 3).
4. **No Steam installed, or the selected drive has no Steam library** → report still produced, game count 0, average falls back to 60 GB. Test: `ScannerTests.NoSteam_UsesFallbackAverage` (Task 7).
5. **Non-zh/en Windows or command failure/timeouts** (DISM, PowerShell) → item `NotMeasured`/`Unknown`, never an exception or wrong number. Test: `SystemSourcesTests.CommandFails_ItemIsNotMeasured` (Task 5).

---

## File Structure

```
E:\项目\CryoSpace\
  CryoSpace.sln, .gitignore (+ .testtmp/, .superpowers/)
  src\CryoSpace.Core\
    Steam\VdfNode.cs, SteamGame.cs, SteamLocator.cs
    Scan\LocalizedText.cs        — record (Zh, En)
    Scan\ScanItem.cs             — ScanItem, ItemCategory, MeasureStatus
    Scan\ScanContext.cs          — inputs for sources (drive, paths, elevation, runner, clock)
    Scan\ICommandRunner.cs       — process runner abstraction + default impl
    Scan\DirectorySizer.cs       — on-disk size of a folder, safe traversal
    Scan\IScanSource.cs
    Scan\Sources\CacheRuleSource.cs + cache-rules.json (EmbeddedResource)
    Scan\Sources\HibernationSource.cs
    Scan\Sources\WindowsOldSource.cs
    Scan\Sources\RestorePointSource.cs
    Scan\Sources\ComponentStoreSource.cs
    Scan\Sources\CompactOsSource.cs
    Scan\Sources\UninstallCandidateSource.cs
    Scan\Sources\SoftwareCompressionEstimateSource.cs
    Scan\Scanner.cs, ScanReport.cs
  src\CryoSpace.Cli\Program.cs   — `scan` command
  tests\CryoSpace.Core.Tests\    — one *Tests.cs per Core file, Fixtures\
```

---

### Task 1: Repo scaffold and VDF parser

Identical to Task 1 of `2026-11-14-core-compression-engine.md` **except Step 1 skips the SDK install** (already done) and `.gitignore` also ignores `.superpowers/`. Interfaces, tests, and commit as written there. Commit also adds `docs/` and `spikes/` (spike `bin/`/`obj/` ignored).

**Produces:** `VdfNode` (see that plan).

---

### Task 2: Steam discovery

Identical to Task 2 of `2026-11-14-core-compression-engine.md`.

**Produces:** `SteamGame` record, `SteamLocator.FindSteamRoot()`, `SteamLocator.LoadGames(string steamRoot)`. Also add `static IReadOnlyList<string> SteamLocator.LoadLibraryPaths(string steamRoot)` (needed by Task 4 for per-library leftovers) with test `LoadLibraryPaths_ReturnsAllLibraries`.

---

### Task 3: Scan model and safe directory sizing

**Files:**
- Create: `Scan/LocalizedText.cs`, `Scan/ScanItem.cs`, `Scan/ScanContext.cs`, `Scan/ICommandRunner.cs`, `Scan/DirectorySizer.cs`, `Scan/IScanSource.cs`
- Test: `tests/CryoSpace.Core.Tests/DirectorySizerTests.cs` (Integration)

**Interfaces:**
- Produces:
  - `sealed record LocalizedText(string Zh, string En) { string For(string lang); }` — `lang` starting with `"zh"` → Zh, else En.
  - `enum ItemCategory { SafeDelete, ShaderCache, System, GameContent, Uninstall, Compression }`
  - `enum MeasureStatus { Measured, Partial, Estimated, NeedsAdmin, NotMeasured }`
  - `sealed record ScanItem(string Id, ItemCategory Category, LocalizedText Title, LocalizedText Explanation, long? Bytes, MeasureStatus Status, bool DefaultChecked, bool Permanent, char FreesDrive, LocalizedText? Caveat = null) { bool FreesOtherDrive(char selected); }`
  - `sealed record CommandResult(int ExitCode, string StdOut, bool TimedOut);`
  - `interface ICommandRunner { CommandResult Run(string exe, string args, TimeSpan timeout); }` + `sealed class ProcessCommandRunner : ICommandRunner` (UTF-8 stdout, kills on timeout).
  - `sealed record ScanContext(char Drive, IReadOnlyDictionary<string,string> Env, bool IsElevated, ICommandRunner Runner, DateTimeOffset Now, string? SteamRoot, long TotalRamBytes) { static ScanContext ForCurrentMachine(char drive); string Expand(string pathWithEnvVars); }` — `Env` holds `TEMP`, `LOCALAPPDATA`, `APPDATA`, `PROGRAMDATA`, `WINDIR`, `SYSTEMDRIVE`; tests pass fake values pointing into `.testtmp`.
  - `sealed record SizeResult(long Bytes, bool Partial, bool AccessDenied);`
  - `static class DirectorySizer { static SizeResult Measure(string root, TimeSpan? minAge = null, DateTimeOffset? now = null); }` — sums **allocated** size (`GetCompressedFileSizeW` rounded up to the volume cluster size); does not follow reparse points (files or directories); when `minAge` is set, skips files whose `LastWriteTimeUtc` is newer than `now − minAge`; access-denied subtrees set `Partial`; root itself denied → `AccessDenied = true`. Missing root → `SizeResult(0,false,false)`.
  - `interface IScanSource { IEnumerable<ScanItem> Scan(ScanContext ctx); }`

- [ ] **Step 1: Failing tests**

```csharp
[Fact] public void SumsNestedFiles_RoundedToCluster() { /* 3 files of 1 byte in nested dirs → 3 * clusterSize */ }
[Fact] public void DoesNotFollowJunctions() { /* dir with 10 MB file + junction to parent (mklink /J via Process) → ≈10 MB, returns */ }
[Fact] public void MinAge_ExcludesRecentFiles() { /* file A LastWriteTime = now-2d, file B = now → only A counted with minAge 24h */ }
[Fact] public void AccessDenied_ReportsPartial() { /* subdir with DENY ACL for current user (icacls) → Partial==true, other files counted */ }
[Fact] public void MissingRoot_IsZero() { }
[Fact] public void LocalizedText_PicksLanguage() => Assert.Equal("缓存", new LocalizedText("缓存","Cache").For("zh-CN"));
```

- [ ] **Step 2: Run** `dotnet test --filter DirectorySizerTests` → FAIL.
- [ ] **Step 3: Implement** — `FindFirstFileExW`-based or `DirectoryInfo.EnumerateFileSystemInfos` with `EnumerationOptions{ AttributesToSkip = 0, IgnoreInaccessible = false, RecurseSubdirectories = false }`, manual recursion, skip `FileAttributes.ReparsePoint`.
- [ ] **Step 4: Run** → PASS (tests clean up ACLs/junctions in `Dispose`).
- [ ] **Step 5: Commit** `feat: scan model and safe directory sizing`

---

### Task 4: Rule-driven cache sources

**Files:**
- Create: `Scan/Sources/CacheRuleSource.cs`, `Scan/Sources/cache-rules.json` (EmbeddedResource)
- Test: `tests/CryoSpace.Core.Tests/CacheRuleSourceTests.cs`

**Interfaces:**
- Consumes: `DirectorySizer`, `ScanContext`, `SteamLocator.LoadLibraryPaths`
- Produces: `sealed class CacheRuleSource : IScanSource { static CacheRuleSource LoadDefault(); CacheRuleSource(IEnumerable<CacheRule> rules); }`, `sealed record CacheRule(string Id, ItemCategory Category, string[] Paths, int MinAgeHours, bool NeedsAdminToMeasure, LocalizedText Title, LocalizedText Explanation, LocalizedText? Caveat);`
  - Paths may contain `%ENV%` vars and the token `{steamlib}` (expanded once per Steam library; one item per library, Id suffixed with drive letter, `FreesDrive` = that library's drive).
  - One `ScanItem` per rule (paths summed). Rules with 0 bytes are omitted. Root access denied and `!ctx.IsElevated` → `NeedsAdmin`.
  - `DefaultChecked` = `Category == SafeDelete`.
- `cache-rules.json` initial content (Ids and paths; write the zh/en text yourself, one plain sentence each saying what it is and what happens if deleted):

| Id | Category | Paths | MinAge h | Caveat |
|---|---|---|---|---|
| `user-temp` | SafeDelete | `%TEMP%` | 24 | |
| `windows-temp` | SafeDelete | `%WINDIR%\Temp` | 24 | |
| `crash-dumps` | SafeDelete | `%LOCALAPPDATA%\CrashDumps`, `%PROGRAMDATA%\Microsoft\Windows\WER\ReportArchive`, `%PROGRAMDATA%\Microsoft\Windows\WER\ReportQueue` | 0 | |
| `wu-download` | SafeDelete | `%WINDIR%\SoftwareDistribution\Download` | 72 | |
| `delivery-opt` | SafeDelete | `%WINDIR%\ServiceProfiles\NetworkService\AppData\Local\Microsoft\Windows\DeliveryOptimization\Cache` | 0 | |
| `pip-cache` | SafeDelete | `%LOCALAPPDATA%\pip\cache` | 0 | "下次安装 Python 包会重新下载" |
| `npm-cache` | SafeDelete | `%LOCALAPPDATA%\npm-cache` | 0 | |
| `installer-leftovers` | SafeDelete | `%LOCALAPPDATA%\Downloaded Installations` | 0 | |
| `steam-downloading` | SafeDelete | `{steamlib}\steamapps\downloading`, `{steamlib}\steamapps\temp` | 0 | "仅在没有进行中或暂停的下载时清理" |
| `shader-nvidia` | ShaderCache | `%LOCALAPPDATA%\NVIDIA\DXCache`, `%LOCALAPPDATA%\NVIDIA\GLCache`, `%LOCALAPPDATA%\NVIDIA Corporation\NV_Cache` | 0 | "清理后游戏首次启动会卡顿" |
| `shader-amd` | ShaderCache | `%LOCALAPPDATA%\AMD\DxCache`, `%LOCALAPPDATA%\AMD\DxcCache`, `%LOCALAPPDATA%\AMD\VkCache` | 0 | same |
| `shader-d3d` | ShaderCache | `%LOCALAPPDATA%\D3DSCache` | 0 | same |
| `shader-steam` | ShaderCache | `{steamlib}\steamapps\shadercache` | 0 | same |

- [ ] **Step 1: Failing tests** (fake env pointing into `.testtmp`, fake Steam root with two libraries):

```csharp
[Fact] public void TempRule_CountsOnlyOldFiles() { }
[Fact] public void SteamLibToken_YieldsOneItemPerLibrary_WithThatDrive() { }
[Fact] public void ShaderCache_IsNotDefaultChecked_AndHasCaveat() { }
[Fact] public void EmptyOrMissingFolders_ProduceNoItem() { }
[Fact] public void DefaultRules_AllHaveZhAndEnText() { /* LoadDefault(): every rule Title/Explanation non-empty in both languages */ }
[Fact] public void DefaultRules_IdsAreUnique() { }
```

- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat: rule-driven cache scan sources with explanations`

---

### Task 5: System-level sources

All are `ItemCategory.System`, `DefaultChecked = false`, `FreesDrive = 'C'` (the system drive letter from `%SYSTEMDRIVE%`).

**Files:**
- Create: `Scan/Sources/HibernationSource.cs`, `WindowsOldSource.cs`, `RestorePointSource.cs`, `ComponentStoreSource.cs`, `CompactOsSource.cs`
- Test: `tests/CryoSpace.Core.Tests/SystemSourcesTests.cs`, fixtures `dism-analyze.zh-CN.txt`, `dism-analyze.en-US.txt` (capture real output from this machine in an elevated prompt: `DISM /Online /Cleanup-Image /AnalyzeComponentStore`; produce the en-US fixture from Microsoft's documented sample)

**Interfaces / rules (each class `: IScanSource`):**

| Class | Id | How measured | Bytes | Status | Permanent |
|---|---|---|---|---|---|
| `HibernationSource` | `hiberfil-reduced` | `FileInfo(<sysdrive>\hiberfil.sys).Length` (works unelevated) vs `ctx.TotalRamBytes` | `size − 0.2 × RAM` if `size > 0.3 × RAM`, else no item | Estimated | false |
| `WindowsOldSource` | `windows-old` | `DirectorySizer.Measure(<sysdrive>\Windows.old)` | measured | Measured / Partial; root denied & unelevated → NeedsAdmin with null bytes | **true** |
| `RestorePointSource` | `restore-points` | elevated: `powershell -NoProfile -Command "(Get-CimInstance Win32_ShadowStorage \| Measure-Object UsedSpace -Sum).Sum"` → integer | parsed | Measured; unelevated → NeedsAdmin; `0` → no item | **true** |
| `ComponentStoreSource` | `winsxs-cleanup` | only when `deep == true` and elevated: `DISM /Online /Cleanup-Image /AnalyzeComponentStore` (timeout 10 min); parse the "Backups and Disabled Features" and "Cache and Temporary Data" size lines **by their position** (5th and 6th size values in output order) | sum | Measured; not deep → NotMeasured; parse failure → NotMeasured | **true** (ResetBase) |
| `CompactOsSource` | `compact-os` | `WofIsExternalFile(<windir>\System32\ntoskrnl.exe)` — if already WOF-backed → no item | `2_500_000_000` | Estimated | false |

`ComponentStoreSource(bool deep)`; others parameterless. Command failures, non-zero exit, timeout, or unparsable output → `NotMeasured` with `Bytes = null`.

- [ ] **Step 1: Failing tests** (fake `ICommandRunner` returning scripted results; fake sysdrive folder in `.testtmp` with a sparse `hiberfil.sys` of chosen length via `FileStream.SetLength`):

```csharp
[Fact] public void Hibernation_Full_EstimatesSavingAgainstReducedSize() { /* RAM 16e9, file 6.4e9 → bytes 3.2e9 */ }
[Fact] public void Hibernation_AlreadyReducedOrOff_NoItem() { /* file 3.2e9 or missing */ }
[Fact] public void WindowsOld_Unelevated_NeedsAdmin() { /* deny ACL on fake Windows.old root */ }
[Fact] public void WindowsOld_Missing_NoItem() { }
[Fact] public void RestorePoints_ParsesCimSum() { /* "18253611008\r\n" → 18253611008 */ }
[Theory, InlineData("dism-analyze.zh-CN.txt"), InlineData("dism-analyze.en-US.txt")]
public void ComponentStore_ParsesBothLocales(string fixture) { }
[Fact] public void CommandFails_ItemIsNotMeasured() { /* exit 1 / timeout / garbage for each command source */ }
[Fact] public void AllSystemItems_FreeSystemDrive_AndAreUnchecked() { }
```

- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Manual check** — on this machine run each source once unelevated and once elevated via a throwaway test or the Task 8 CLI; numbers must be plausible (hiberfil.sys here is 6.74 GB).
- [ ] **Step 6: Commit** `feat: system-level scan sources (read-only)`

---

### Task 6: Uninstall candidates

**Files:**
- Create: `Scan/Sources/UninstallCandidateSource.cs`
- Test: `tests/CryoSpace.Core.Tests/UninstallCandidateSourceTests.cs`

**Interfaces:**
- Consumes: `SteamLocator.LoadGames`, `ScanContext.SteamRoot`, `ScanContext.Now`
- Produces: `sealed class UninstallCandidateSource : IScanSource { const int MinIdleDays = 30; }` — one item per Steam game whose `InstallPath` is on `ctx.Drive` and `LastPlayed` is null or ≤ `Now − 30 days`; `Id = "uninstall-<appid>"`, `Bytes = SizeOnDisk`, `Status = Measured`, `DefaultChecked = false`, `Permanent = true`, Title = game name (same in zh/en), Explanation states days since last played ("从未玩过" / "never played" when null). Ordered by `Bytes` descending. No Steam root → no items. Cloud-save status is **not** checked here (stage 3).

- [ ] **Step 1: Failing tests**

```csharp
[Fact] public void ListsIdleGamesOnSelectedDrive_LargestFirst() { }
[Fact] public void RecentlyPlayedGame_IsNotListed() { /* 29 days */ }
[Fact] public void NeverPlayed_IsListed_WithNeverPlayedText() { }
[Fact] public void GameOnOtherDrive_IsNotListed() { }
[Fact] public void NoSteam_NoItems() { }
```

- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat: list long-unplayed Steam games as uninstall candidates`

**Addendum to Task 6 — software compression estimate (spec §6A):**
- Create `Scan/Sources/SoftwareCompressionEstimateSource.cs`: one item `Id = "compress-software"`, `Category = Compression`, `DefaultChecked = true`, `Permanent = false`, `Status = Estimated`, `FreesDrive` = system drive. Bytes = Σ `DirectorySizer.Measure` of each first-level folder under `%ProgramFiles%`, `%ProgramFiles(x86)%`, `%LOCALAPPDATA%\Programs` (and second level under `Microsoft`, `Google`, `Tencent`), **excluding** folders matching `software-exclusions.json` (EmbeddedResource; initial patterns: `Microsoft\Edge*`, `Google\Chrome`, `Tencent\QQ*`, `Tencent\WeChat*`, `Common Files`, `Windows Defender`, `WindowsApps`, `Riot Vanguard`, `AntiCheatExpert`, `EasyAntiCheat*`, `BattlEye`, `NVIDIA Corporation`, `AMD`, `Intel`, `McAfee`, `Norton*`, `Kaspersky*`, `InstallShield Installation Information`), multiplied by **0.45** (median XPRESS16K saving from the 2026-11-14 spike, rounded down). Explanation says it is an estimate for "更快" mode.
- Tests in `SoftwareCompressionEstimateSourceTests.cs`: `ExcludesListedFolders`, `AppliesRatio`, `NoProgramFolders_NoItem`.
- `ScanReport` (Task 7): `Compression` items count toward `ReclaimDefaultBytes` and `ReclaimAllBytes`.

---

### Task 7: Scanner, report, and "how many more games" math

**Files:**
- Create: `Scan/Scanner.cs`, `Scan/ScanReport.cs`
- Test: `tests/CryoSpace.Core.Tests/ScannerTests.cs`

**Interfaces:**
- Consumes: all sources, `SteamLocator`
- Produces:
  - `sealed record DriveSummary(char Drive, long TotalBytes, long FreeBytes, long SteamGamesBytes, int SteamGameCount);` — from `DriveInfo` + Steam games on that drive.
  - `sealed record CategoryTotal(ItemCategory Category, long Bytes, int Items, bool AnyUnmeasured);`
  - `sealed record CapacityEstimate(long AverageGameBytes, bool AverageIsFallback, long ReclaimDefaultBytes, long ReclaimAllBytes, int MoreGamesDefault, int MoreGamesAll);`
    - `ReclaimDefaultBytes` = Σ bytes of `DefaultChecked` items that free the selected drive.
    - `ReclaimAllBytes` = Σ bytes of all items that free the selected drive **except `Uninstall`** (uninstalling a game does not mean "fit more games").
    - `MoreGames* = floor((FreeBytes + Reclaim*) / AverageGameBytes) − floor(FreeBytes / AverageGameBytes)`, minimum 0. (Counts games gained, not total capacity.)
    - Average = mean `SizeOnDisk` of Steam games on the drive when ≥ 3, else `60_000_000_000` with `AverageIsFallback = true`.
  - `sealed record ScanReport(DriveSummary Drive, IReadOnlyList<ScanItem> Items, IReadOnlyList<CategoryTotal> Totals, CapacityEstimate Capacity, bool WasElevated, DateTimeOffset ScannedAt);`
  - `sealed class Scanner { Scanner(IEnumerable<IScanSource> sources); static Scanner CreateDefault(bool deep); ScanReport Run(ScanContext ctx, IProgress<string>? progress = null); }` — a source that throws is caught, reported via `progress`, and skipped (scan never fails as a whole). Null-byte items are excluded from sums but set `AnyUnmeasured`.

- [ ] **Step 1: Failing tests** (fake sources returning fixed items; fake `DriveSummary` via an internal overload `Run(ScanContext, DriveSummary)`):

```csharp
[Fact] public void Capacity_CountsGainedGames() {
    // free 27 GB, avg 60 GB, default reclaim 40 GB → floor(67/60)-floor(27/60) = 1
}
[Fact] public void ReclaimAll_ExcludesUninstallAndOtherDriveItems() { }
[Fact] public void FewerThan3Games_UsesFallbackAverage() { }
[Fact] public void NoSteam_UsesFallbackAverage() { }
[Fact] public void NullBytesItems_ExcludedFromSums_FlagUnmeasured() { }
[Fact] public void ThrowingSource_IsSkipped_ScanCompletes() { }
```

- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat: scanner aggregates sources into report with capacity estimate`

---

### Task 8: CLI `scan` and real-machine run

**Files:**
- Create: `src/CryoSpace.Cli/CryoSpace.Cli.csproj` (`net10.0-windows`, **asInvoker** manifest — no forced elevation), `src/CryoSpace.Cli/Program.cs`

**Interfaces:**
- `cryospace scan [--drive X] [--lang zh|en] [--deep] [--json <file>]`
  - `--drive` default: drive of the first Steam library, else system drive. `--lang` default from `CultureInfo.CurrentUICulture`.
  - Output: drive summary line; per category a header with total, then each item: title, size (GB, 1 decimal) or status text (`需要管理员权限` / `未测量（加 --deep）` / `估算`), `[永久]` marker, `[腾出的是 C 盘]` when `FreesOtherDrive`, explanation and caveat on the next line, `☑/☐` default marker. Footer: "默认勾选可腾出 X G → 还能再装 N 款大作；全部可腾出 Y G → 还能再装 M 款（按平均 Z G/款{，参考值}）". When unelevated, a final hint: "以管理员身份运行可测量更多项目".
  - Exit codes: 0 ok, 1 usage error.
- [ ] **Step 1: Implement** (hand-parsed args, no NuGet).
- [ ] **Step 2: Build + full tests** `dotnet build -c Release` (0 warnings) and `dotnet test` → all PASS.
- [ ] **Step 3: Real run** on this machine: `scan --drive C`, `scan --drive E`, then elevated `scan --drive C --deep`.
  Expected sanity (from earlier manual survey, 2026-11-11): C: `compress-software` ≈ 8–11 GB, `user-temp` ≈ 4 GB, `pip-cache` ≈ 4 GB, `installer-leftovers` ≈ 1 GB, NVIDIA shader cache present, `hiberfil-reduced` ≈ 3–5 GB; E: Steam uninstall candidates include NBA 2K27 (if idle ≥ 30 d). Verify nothing on disk changed: `git status` clean and the sizes of scanned folders unchanged between two consecutive runs (± normal churn).
- [ ] **Step 4: Commit** `feat: cryospace scan CLI`
- [ ] **Step 5: Report to user** — paste the zh output for C: and E: (this is what the Demo will tell a real user).
