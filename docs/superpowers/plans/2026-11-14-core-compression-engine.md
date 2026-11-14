# CryoSpace 核心压缩引擎 Implementation Plan

> **Status (2026-11-14):** Deferred to spec v2 stage 4. Tasks 1–2 are executed as part of `2026-11-14-phase1-scan-engine.md`. Before executing the rest, add a fast local "expected saving" pre-check that skips games under 3% (spec v2 §6).

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A command-line tool that finds the user's Steam games, picks the best WOF compression algorithm for each game on this machine under a load-time budget, compresses the game, verifies it did not get slower, and restores it automatically if it did.

**Architecture:** A `CryoSpace.Core` class library holds all logic (Steam discovery, safety filters, WOF P/Invoke, cold-read benchmarking, algorithm selection, per-game pipeline, state). A thin `CryoSpace.Cli` console app exposes it. Later plans (background guard, cleanup/scan report, UI, Steamworks/Demo/installer) build on `CryoSpace.Core` unchanged.

**Tech Stack:** C# / .NET 10 (`net10.0-windows`), xUnit, no third-party runtime dependencies.

**Spec:** `docs/superpowers/specs/2026-11-11-cryospace-design.md` (sections 1, 5, 6, 7 are implemented here; sections 3, 4-cleanup, 8-Steamworks/installer, 9.3–9.5 are later plans).

## Global Constraints

- Transparent compression only, via Windows WOF (`wofutil.dll` / `FSCTL_*_EXTERNAL_BACKING`). No archive/unpack-before-play mode.
- Algorithms: `Xpress4K`, `Xpress8K`, `Xpress16K`, `Lzx`. Chosen per machine × per game, never globally.
- Load-time budget: slowdown limit default **5%**, user-settable, maximum **10%**; valid range 0–10 inclusive. Measured as cold file-read time of sampled game files (spec §5 — this is an approximation of load time, and CLI output must say so).
- After compressing, re-measure; if slowdown exceeds the limit, restore (decompress) the whole game automatically.
- Hard safety rules (not user-disableable): never touch `C:\Windows`, drivers, AV; skip games with kernel anti-cheat markers or on the frequently-updated list; skip DirectStorage games; skip low-yield file types.
- Never operate on a game whose process is running.
- No third-party NuGet packages in `CryoSpace.Core` or `CryoSpace.Cli` (test projects may use xUnit).
- Git commits must NOT include a `Co-Authored-By: Claude` trailer (user preference).
- Repo root: `E:\项目\CryoSpace` (path contains non-ASCII characters; every path API must handle it).

## Review Focus

1. **Game launched or Steam starts updating mid-compression** → individual locked/changed files are skipped and reported, the run does not crash, and state is not marked "compressed" for files that weren't. Test: `GameCompressorTests.LockedFile_IsSkippedAndReported` (Task 8).
2. **Run interrupted (crash, power loss, Ctrl+C)** → state records `InProgress`; re-running `compress` or `restore` on that game finishes cleanly (both operations are idempotent per file). Test: `GameCompressorTests.CompressTwice_IsIdempotent` and `RestoreOnUncompressedGame_IsNoOp` (Task 8).
3. **Library on a non-NTFS volume (exFAT USB drive) or WOF unavailable** → clear "this drive doesn't support compression" message, no partial work. Test: `WofCompressorTests.NonNtfsFileSystems_AreNotSupported` (Task 3, unit-tests the file-system-name check; `GameCompressor.Compress` on such a volume returns `Skipped_NotSupported` without touching files).
4. **Almost no free space** (the target users' normal state) → benchmark temp copies need room; if free space < 2 × sample size, shrink sample; if < 64 MB, refuse with a clear message. Test: `SampleSelectorTests.ShrinksSampleToFreeSpace` (Task 6).
5. **Non-ASCII and long paths** (`E:\项目\…`, game folders > 260 chars) → all file operations use `\\?\`-safe APIs. Test: `WofCompressorTests.CompressesFileUnderNonAsciiLongPath` (Task 3).

---

## File Structure

```
E:\项目\CryoSpace\
  CryoSpace.sln
  .gitignore
  src\CryoSpace.Core\
    CryoSpace.Core.csproj
    Steam\VdfNode.cs            — tiny Valve KeyValues text parser
    Steam\SteamLocator.cs       — finds Steam root, libraries, games, last-played
    Steam\SteamGame.cs          — record
    Wof\WofAlgorithm.cs         — enum
    Wof\WofNative.cs            — P/Invoke only
    Wof\WofCompressor.cs        — per-file compress / decompress / query
    Safety\SafetyRules.cs       — loads rules.json, game-level + file-level verdicts
    Safety\rules.json           — embedded resource
    Bench\ColdReader.cs         — cold (uncached) timed reads
    Bench\SampleSelector.cs     — picks sample files under a byte cap
    Bench\AlgorithmSelector.cs  — pure decision function
    Bench\BenchmarkRunner.cs    — copies sample to temp, compresses per algorithm, measures
    Pipeline\GameCompressor.cs  — orchestrates analyze / compress / verify / restore
    Pipeline\StateStore.cs      — JSON state per game
  src\CryoSpace.Cli\
    CryoSpace.Cli.csproj
    Program.cs                  — list | analyze | compress | restore | status
  tests\CryoSpace.Core.Tests\
    CryoSpace.Core.Tests.csproj
    Fixtures\*.vdf, *.acf
    (one *Tests.cs per Core file)
```

Integration tests that touch the real file system carry `[Trait("Category","Integration")]` and create their temp folders under `E:\项目\CryoSpace\.testtmp\` (NTFS, non-ASCII path on purpose); `.testtmp/` is git-ignored.

---

### Task 1: Toolchain, repo, and VDF parser

**Files:**
- Create: `CryoSpace.sln`, `.gitignore`, `src/CryoSpace.Core/CryoSpace.Core.csproj`, `src/CryoSpace.Core/Steam/VdfNode.cs`
- Create: `tests/CryoSpace.Core.Tests/CryoSpace.Core.Tests.csproj`, `tests/CryoSpace.Core.Tests/VdfNodeTests.cs`, `tests/CryoSpace.Core.Tests/Fixtures/libraryfolders.vdf`

**Interfaces:**
- Produces:
  - `sealed class VdfNode { string? Value; IReadOnlyDictionary<string, VdfNode> Children; VdfNode? this[string key]; static VdfNode Parse(string text); }` — keys case-insensitive; duplicate keys: last wins.

- [ ] **Step 1: Install .NET 10 SDK and initialize repo**

Run: `winget install --id Microsoft.DotNet.SDK.10 -e --accept-source-agreements --accept-package-agreements` then `dotnet --list-sdks`
Expected: a `10.0.x` line. Then in `E:\项目\CryoSpace`: `git init`, `dotnet new sln`, `dotnet new classlib -n CryoSpace.Core -o src/CryoSpace.Core -f net10.0`, set `<TargetFramework>net10.0-windows</TargetFramework>`, `<Nullable>enable</Nullable>`, `<AllowUnsafeBlocks>true</AllowUnsafeBlocks>`; `dotnet new xunit -n CryoSpace.Core.Tests -o tests/CryoSpace.Core.Tests -f net10.0` (retarget to `net10.0-windows`), add both to the sln, add project reference. `.gitignore` = `dotnet new gitignore` + `.testtmp/`.

- [ ] **Step 2: Write failing tests** — fixture is a real-format `libraryfolders.vdf` with two libraries (`C:\\Program Files (x86)\\Steam`, `E:\\Steam`) and an `apps` block.

```csharp
[Fact] public void Parse_ReadsNestedValues() {
    var root = VdfNode.Parse(File.ReadAllText("Fixtures/libraryfolders.vdf"));
    Assert.Equal(@"E:\Steam", root["libraryfolders"]!["1"]!["path"]!.Value);
}
[Fact] public void Parse_UnescapesBackslashesAndQuotes() {
    var n = VdfNode.Parse("\"a\" { \"p\" \"C:\\\\x\\\"y\" }");
    Assert.Equal("C:\\x\"y", n["a"]!["p"]!.Value);
}
[Fact] public void Parse_KeysAreCaseInsensitive() =>
    Assert.NotNull(VdfNode.Parse("\"AppState\" { \"Name\" \"x\" }")["appstate"]!["name"]);
[Fact] public void Parse_IgnoresLineComments() =>
    Assert.Equal("1", VdfNode.Parse("// c\n\"k\" \"1\"")["k"]!.Value);
```

- [ ] **Step 3: Run** `dotnet test --filter VdfNodeTests` → FAIL (type missing).
- [ ] **Step 4: Implement `VdfNode.Parse`** — hand-written tokenizer: quoted strings with `\\` `\"` `\n` `\t` escapes, `{`, `}`, `//` comments. Root is an unnamed node whose children are the top-level keys.
- [ ] **Step 5: Run** → PASS.
- [ ] **Step 6: Commit** spec + plan + scaffold: `git add -A && git commit -m "chore: scaffold solution, add VDF parser"`

---

### Task 2: Steam discovery

**Files:**
- Create: `src/CryoSpace.Core/Steam/SteamGame.cs`, `src/CryoSpace.Core/Steam/SteamLocator.cs`
- Test: `tests/CryoSpace.Core.Tests/SteamLocatorTests.cs`, fixtures `appmanifest_289070.acf`, `localconfig.vdf`

**Interfaces:**
- Consumes: `VdfNode.Parse`
- Produces:
  - `sealed record SteamGame(int AppId, string Name, string InstallPath, string LibraryPath, long SizeOnDisk, DateTimeOffset? LastPlayed);`
  - `static class SteamLocator { static string? FindSteamRoot(); static IReadOnlyList<SteamGame> LoadGames(string steamRoot); }`
  - `LoadGames` reads `<root>\steamapps\libraryfolders.vdf`, every `<lib>\steamapps\appmanifest_*.acf` (`appid`, `name`, `installdir`, `SizeOnDisk`), and the newest `<root>\userdata\*\config\localconfig.vdf` → `UserLocalConfigStore/Software/Valve/Steam/apps/<appid>/LastPlayed` (unix seconds). `InstallPath = <lib>\steamapps\common\<installdir>`. Games whose `InstallPath` does not exist are omitted. Tools such as `Steamworks Shared` (appid 228980) are omitted.
  - `FindSteamRoot` reads `HKCU\Software\Valve\Steam\SteamPath`, normalizes `/` to `\`.

- [ ] **Step 1: Failing tests** — build a fake Steam tree under `.testtmp` from fixtures (root with `userdata\123\config\localconfig.vdf`, one library with manifest for appid 289070 "Sid Meier's Civilization VI" and its `common\Sid Meier's Civilization VI` folder, plus a manifest whose folder is missing, plus 228980).

```csharp
[Fact] public void LoadGames_ReturnsInstalledGamesWithLastPlayed() {
    var g = Assert.Single(SteamLocator.LoadGames(fakeRoot));
    Assert.Equal(289070, g.AppId);
    Assert.Equal(DateTimeOffset.FromUnixTimeSeconds(1762000000), g.LastPlayed);
    Assert.EndsWith(@"steamapps\common\Sid Meier's Civilization VI", g.InstallPath);
}
[Fact] public void LoadGames_NoLocalConfig_LastPlayedIsNull() { /* delete userdata, assert null */ }
```

- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Manual check** — a throwaway test or `dotnet run` snippet calling `LoadGames(FindSteamRoot()!)` on this machine lists Civilization VI, NBA 2K27, CS:GO, etc. from `E:\Steam`.
- [ ] **Step 6: Commit** `feat: discover Steam games and last-played time`

---

### Task 3: WOF per-file compression

**Files:**
- Create: `src/CryoSpace.Core/Wof/WofAlgorithm.cs`, `Wof/WofNative.cs`, `Wof/WofCompressor.cs`
- Test: `tests/CryoSpace.Core.Tests/WofCompressorTests.cs` (Integration)

**Interfaces:**
- Produces:
  - `enum WofAlgorithm { Xpress4K = 0, Lzx = 1, Xpress8K = 2, Xpress16K = 3 }` (values are the Windows `FILE_PROVIDER_COMPRESSION_*` constants).
  - `enum FileOpResult { Done, AlreadyInState, Skipped_Locked, Skipped_NotSupported, Failed }`
  - `static class WofCompressor {`
    `  static FileOpResult Compress(string path, WofAlgorithm alg);` — `FSCTL_SET_EXTERNAL_BACKING` with `WOF_EXTERNAL_INFO{Version=1, Provider=WOF_PROVIDER_FILE(2)}` + `FILE_PROVIDER_EXTERNAL_INFO_V1{Version=1, Algorithm, Flags=0}`. `ERROR_COMPRESSION_NOT_BENEFICIAL` (344) → `AlreadyInState` (file left as-is). Sharing violation → `Skipped_Locked`.
    `  static FileOpResult Decompress(string path);` — `FSCTL_DELETE_EXTERNAL_BACKING`; "not externally backed" → `AlreadyInState`.
    `  static WofAlgorithm? Query(string path);` — `WofIsExternalFile`.
    `  static long SizeOnDisk(string path);` — `GetCompressedFileSizeW`.
    `  static bool VolumeSupportsWof(string anyPathOnVolume);` — true only if file system name is `NTFS`. `}`
  - Read-only attribute: clear before, restore after, for both operations.

- [ ] **Step 1: Failing tests** (each creates a 4 MB highly compressible file — repeated text — under `.testtmp\压缩测试\` + a nested folder chain making the full path > 300 chars):

```csharp
[Theory, InlineData(WofAlgorithm.Xpress4K), InlineData(WofAlgorithm.Xpress8K),
         InlineData(WofAlgorithm.Xpress16K), InlineData(WofAlgorithm.Lzx)]
public void Compress_ShrinksSizeOnDisk_AndQueryReportsAlgorithm(WofAlgorithm a) {
    Assert.Equal(FileOpResult.Done, WofCompressor.Compress(f, a));
    Assert.Equal(a, WofCompressor.Query(f));
    Assert.True(WofCompressor.SizeOnDisk(f) < new FileInfo(f).Length / 2);
    Assert.Equal(original, File.ReadAllBytes(f));            // content unchanged
}
[Fact] public void Decompress_RestoresAndIsIdempotent() { /* Done, then AlreadyInState, Query == null */ }
[Fact] public void CompressesFileUnderNonAsciiLongPath() { /* long-path file, Done */ }
[Fact] public void LockedFile_ReturnsSkippedLocked() { /* hold FileShare.None handle */ }
[Fact] public void ReadOnlyFile_CompressesAndStaysReadOnly() { }
[Theory, InlineData("FAT32", false), InlineData("exFAT", false), InlineData("ReFS", false), InlineData("NTFS", true)]
public void NonNtfsFileSystems_AreNotSupported(string fs, bool ok) =>
    Assert.Equal(ok, WofCompressor.IsWofFileSystem(fs));   // internal static; VolumeSupportsWof = IsWofFileSystem(GetVolumeInformationW name)
```

- [ ] **Step 2: Run** `dotnet test --filter WofCompressorTests` → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat: per-file WOF compress/decompress/query`

---

### Task 4: Cold-read measurement

This is the measuring stick for the user's main requirement (decompression time), so it must actually bypass the file cache — including for WOF-compressed files.

**Files:**
- Create: `src/CryoSpace.Core/Bench/ColdReader.cs`
- Test: `tests/CryoSpace.Core.Tests/ColdReaderTests.cs` (Integration)

**Interfaces:**
- Produces: `static class ColdReader { static TimeSpan ReadAll(IReadOnlyList<string> files, int repeats = 3); }` — returns the **median** of `repeats` passes; each pass reads the files in 1 MiB blocks with **8 files in parallel** (`Parallel.ForEach`, MaxDegreeOfParallelism = 8), with the OS cache bypassed. Spike 2026-11-14 showed single-threaded reads exaggerate slowdown on fast NVMe (+54% vs −14% for XPRESS8K on the same files); parallel reads match how modern games load. See `docs/spikes/2026-11-14-algo-bench.md`.

- [ ] **Step 1: Failing tests**

```csharp
[Fact] public void ColdRead_IsSlowerThanWarmCachedRead() {
    // 256 MiB random (incompressible) file; warm read must NOT use FILE_FLAG_SEQUENTIAL_SCAN (it evicts behind and made the spike's warm baseline look cold)
    var warm = TimeWarmRead(f);              // plain FileStream after a priming read
    var cold = ColdReader.ReadAll(new[]{f});
    Assert.True(cold > warm * 1.5, $"cold {cold} warm {warm}: cache not bypassed");
}
[Fact] public void ColdRead_WorksOnWofCompressedFile_AndBypassesCache() { /* same 256 MiB file but compressible, Lzx-compressed: cold > warm * 1.5 */ }
[Fact] public void ColdRead_RepeatedRuns_VaryLessThan25Percent() { }
```

- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** — open with `FILE_FLAG_NO_BUFFERING | FILE_FLAG_SEQUENTIAL_SCAN` via `CreateFileW`, sector-aligned buffer (`NativeMemory.AlignedAlloc`, 4096 alignment). **Verify empirically that this works on WOF-compressed files.** If `NO_BUFFERING` fails or the cold/warm test fails for WOF files, fall back to purging the file's cache before each pass by opening and closing it with `FILE_FLAG_NO_BUFFERING` and reading through a normal handle; document which method is used in a code comment with the measured numbers.
- [ ] **Step 4: Run** → PASS on `E:` (and on `C:` if both are SSD; note results in the commit message).
- [ ] **Step 5: Commit** `feat: cold-read timing that bypasses file cache`

---

### Task 5: Safety rules

**Files:**
- Create: `src/CryoSpace.Core/Safety/SafetyRules.cs`, `src/CryoSpace.Core/Safety/rules.json` (EmbeddedResource)
- Test: `tests/CryoSpace.Core.Tests/SafetyRulesTests.cs`

**Interfaces:**
- Produces:
  - `enum GameVerdict { Allowed, Excluded_AntiCheat, Excluded_FrequentUpdates, Excluded_DirectStorage, Excluded_ProtectedPath, Excluded_GameRunning, Excluded_UserExcluded }`
  - `sealed class SafetyRules { static SafetyRules LoadDefault(); GameVerdict CheckGame(SteamGame g, IReadOnlySet<int> userExcludedAppIds, Func<string,bool> isAnyProcessRunningUnder); bool ShouldCompressFile(string path, long length); }`
- `rules.json` content (my initial lists; extend freely):
  - `antiCheatMarkers` (file or folder name, case-insensitive, searched to depth 3): `EasyAntiCheat`, `EasyAntiCheat_EOS`, `EasyAntiCheat_x64.dll`, `BattlEye`, `BEService.exe`, `BEService_x64.exe`, `vgk.sys`, `nProtect`, `xigncode`, `mhyprot2.sys`
  - `frequentUpdateAppIds`: `730` (CS2), `570` (Dota 2), `578080` (PUBG), `1172470` (Apex), `440` (TF2), `252490` (Rust), `2357570` (Overwatch 2)
  - `directStorageMarkers`: `dstorage.dll`, `dstoragecore.dll`
  - `skipExtensions`: `.mp4 .webm .bik .bk2 .usm .mkv .avi .jpg .jpeg .png .ogg .mp3 .opus .wem .bnk .zip .7z .rar .gz .xz .zst .cab .pak .utoc .ucas .vhdx .vhd .db .sqlite`
  - `minFileBytes`: `4096`
  - Protected roots (hard-coded in C#, not JSON): `%WINDIR%`, `%ProgramFiles%\Windows Defender`, `%SystemRoot%\System32\drivers`.

- [ ] **Step 1: Failing tests**

```csharp
[Fact] public void Game_WithEasyAntiCheatFolder_IsExcluded() => Assert.Equal(GameVerdict.Excluded_AntiCheat, …);
[Fact] public void Cs2_IsExcludedAsFrequentUpdates() { }
[Fact] public void Game_WithDstorageDll_IsExcluded() { }
[Fact] public void Game_WhileProcessRunningUnderInstallPath_IsExcluded() { }
[Fact] public void UserExcludedAppId_IsExcluded() { }
[Fact] public void PlainGame_IsAllowed() { }
[Theory, InlineData("a.mp4",1_000_000,false), InlineData("a.dll",1_000_000,true),
         InlineData("a.dll",1000,false), InlineData("A.PAK",1_000_000,false)]
public void ShouldCompressFile(string name, long len, bool expected) { }
[Fact] public void PathUnderWindir_IsExcludedProtected() { }
```

- [ ] **Step 2: Run** → FAIL. **Step 3: Implement** (`isAnyProcessRunningUnder` default implementation in Pipeline uses `Process.GetProcesses()` + `MainModule.FileName` with access errors swallowed). **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat: hard-coded safety rules for games and files`

---

### Task 6: Sample selection and algorithm choice

**Files:**
- Create: `src/CryoSpace.Core/Bench/SampleSelector.cs`, `src/CryoSpace.Core/Bench/AlgorithmSelector.cs`
- Test: `tests/CryoSpace.Core.Tests/SampleSelectorTests.cs`, `AlgorithmSelectorTests.cs`

**Interfaces:**
- Produces:
  - `static class SampleSelector { const long DefaultCapBytes = 512L * 1024 * 1024; static IReadOnlyList<string> Pick(IReadOnlyList<(string Path, long Length)> eligibleFiles, long capBytes, long freeBytesOnVolume, int seed); }` — effective cap = `min(capBytes, freeBytes / 2)`; returns empty if effective cap < 64 MiB. Selection is size-stratified and deterministic for a given seed, so the sample's mix of large/small files resembles the game's.
  - `sealed record AlgoMeasurement(WofAlgorithm Algorithm, long CompressedBytes, TimeSpan ReadTime);`
  - `sealed record BenchResult(long SampleBytes, TimeSpan BaselineReadTime, IReadOnlyList<AlgoMeasurement> Measurements);`
  - `sealed record Choice(WofAlgorithm? Algorithm, double SavingRatio, double SlowdownRatio, string Reason);`
  - `static class AlgorithmSelector { const double MinSavingRatio = 0.03; static Choice Choose(BenchResult r, double maxSlowdownPercent); static long EstimateSavedBytes(long gameBytes, Choice c); }`
  - Rule: `slowdown = (ReadTime − Baseline) / Baseline` (negative allowed — compression can be faster on slow disks); `saving = 1 − Compressed / SampleBytes`. Among algorithms with `slowdown ≤ max/100`, pick the largest saving; tie → faster. If none qualifies or best saving < `MinSavingRatio` → `Algorithm = null` with Reason `"over_budget"` / `"not_worth_it"`. `maxSlowdownPercent` outside [0,10] → `ArgumentOutOfRangeException`.

- [ ] **Step 1: Failing tests**

```csharp
// Baseline 1000 ms, sample 1000 bytes
[Fact] public void PicksMostSavingWithinBudget() {
    var r = Bench(1000, (Xpress4K,800,1010),(Xpress8K,750,1040),(Xpress16K,720,1070),(Lzx,650,1300));
    Assert.Equal(WofAlgorithm.Xpress8K, AlgorithmSelector.Choose(r, 5).Algorithm);
    Assert.Equal(WofAlgorithm.Xpress16K, AlgorithmSelector.Choose(r, 10).Algorithm);
}
[Fact] public void AllOverBudget_ReturnsNull_OverBudget() { }
[Fact] public void TinySaving_ReturnsNull_NotWorthIt() { /* saving 0.02 */ }
[Fact] public void FasterThanBaseline_IsAllowed() { /* Lzx 900 ms → chosen at 0% */ }
[Fact] public void LimitAbove10_Throws() => Assert.Throws<ArgumentOutOfRangeException>(() => AlgorithmSelector.Choose(r, 10.5));
[Fact] public void EstimateSavedBytes_ScalesSampleRatio() => Assert.Equal(25_000_000_000, …(100_000_000_000, saving 0.25));
[Fact] public void ShrinksSampleToFreeSpace() { /* free 300 MiB → total ≤ 150 MiB */ }
[Fact] public void RefusesWhenFreeSpaceTooLow() { /* free 100 MiB → empty */ }
[Fact] public void Pick_IsDeterministicForSeed() { }
```

- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat: sample selection and budget-constrained algorithm choice`

---

### Task 7: Benchmark runner

**Files:**
- Create: `src/CryoSpace.Core/Bench/BenchmarkRunner.cs`
- Test: `tests/CryoSpace.Core.Tests/BenchmarkRunnerTests.cs` (Integration)

**Interfaces:**
- Consumes: `SampleSelector.Pick`, `WofCompressor`, `ColdReader.ReadAll`, `SafetyRules.ShouldCompressFile`
- Produces: `static class BenchmarkRunner { static BenchResult Run(SteamGame game, SafetyRules rules, long capBytes = SampleSelector.DefaultCapBytes, IProgress<string>? progress = null); }`
  - Temp dir: `<LibraryPath>\steamapps\.cryospace-bench\<AppId>\` (same volume as the game, so disk speed matches). One uncompressed copy is the baseline; then for each of the 4 algorithms: compress all copies, measure `ColdReader`, record summed `SizeOnDisk`, decompress. Temp dir is deleted in `finally`, and any stale `.cryospace-bench` from a previous crash is deleted at start.
  - Throws `InsufficientSpaceException` if `Pick` returns empty.

- [ ] **Step 1: Failing tests** — fake game of 40 files (mix of compressible text 1–20 MB and random data) under `.testtmp`:

```csharp
[Fact] public void Run_MeasuresAllFourAlgorithms_AndCleansUp() {
    var r = BenchmarkRunner.Run(fakeGame, rules, capBytes: 128L << 20);
    Assert.Equal(4, r.Measurements.Count);
    Assert.True(r.Measurements.Single(m => m.Algorithm == WofAlgorithm.Lzx).CompressedBytes
              <= r.Measurements.Single(m => m.Algorithm == WofAlgorithm.Xpress4K).CompressedBytes);
    Assert.False(Directory.Exists(benchDir));
}
[Fact] public void Run_DoesNotModifyOriginalGameFiles() { /* hashes + Query()==null before/after */ }
[Fact] public void Run_RemovesStaleBenchDirFromPreviousCrash() { }
```

- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat: per-game algorithm benchmark on sampled files`

---

### Task 8: Game pipeline and state

**Files:**
- Create: `src/CryoSpace.Core/Pipeline/StateStore.cs`, `src/CryoSpace.Core/Pipeline/GameCompressor.cs`
- Test: `tests/CryoSpace.Core.Tests/StateStoreTests.cs`, `GameCompressorTests.cs` (Integration)

**Interfaces:**
- Consumes: everything above.
- Produces:
  - `enum GameState { Uncompressed, InProgress, Compressed, RestoredAfterSlowdown }`
  - `sealed record GameRecord(int AppId, GameState State, WofAlgorithm? Algorithm, long OriginalBytes, long OnDiskBytes, double MeasuredSlowdown, DateTimeOffset UpdatedAt, IReadOnlyList<string> SampleRelativePaths);`
  - `sealed class StateStore { StateStore(string filePath); GameRecord? Get(int appId); void Put(GameRecord r); IReadOnlyList<GameRecord> All(); }` — default path `%LocalAppData%\CryoSpace\state.json`; atomic write (temp file + `File.Replace`).
  - `sealed record Analysis(SteamGame Game, GameVerdict Verdict, Choice? Choice, long EstimatedSavedBytes);`
  - `sealed record CompressReport(GameState FinalState, WofAlgorithm? Algorithm, long OriginalBytes, long OnDiskBytes, double MeasuredSlowdown, int FilesDone, int FilesSkipped, IReadOnlyList<string> SkippedPaths);`
  - `sealed class GameCompressor { GameCompressor(SafetyRules rules, StateStore state); Analysis Analyze(SteamGame g, double maxSlowdownPercent); CompressReport Compress(SteamGame g, double maxSlowdownPercent, IProgress<string>? p = null); CompressReport Restore(SteamGame g); }`
  - `Compress` flow: verdict ≠ Allowed → report without touching files. Else `Analyze` → if `Choice.Algorithm` null, stop. Mark `InProgress` → compress every eligible file (parallel across files, `Environment.ProcessorCount / 2` workers, threads at `BelowNormal` priority) → verify: `ColdReader` on the in-place sample files (same paths as the benchmark sample) vs `BenchResult.BaselineReadTime`; if slowdown > limit → `Restore` and state `RestoredAfterSlowdown`; else `Compressed`.
  - Files already compressed with the chosen algorithm count as done (idempotence); files compressed with a different algorithm are recompressed.

- [ ] **Step 1: Failing tests**

```csharp
[Fact] public void StateStore_RoundTrips_AndSurvivesNonAsciiPath() { }
[Fact] public void Compress_ThenRestore_LeavesFilesByteIdenticalAndUncompressed() { }
[Fact] public void Compress_ShrinksOnDiskBytes_AndRecordsCompressed() { }
[Fact] public void LockedFile_IsSkippedAndReported() { /* hold one file open; FilesSkipped==1, path listed, state Compressed */ }
[Fact] public void CompressTwice_IsIdempotent() { /* second run FilesDone==0 new work, state unchanged */ }
[Fact] public void RestoreOnUncompressedGame_IsNoOp() { }
[Fact] public void InProgressStateFromCrash_CompressResumes() { /* pre-seed InProgress, half files compressed */ }
[Fact] public void VerifySlowdownOverLimit_RestoresAutomatically() { /* inject a ColdReader delegate that reports +20% */ }
[Fact] public void ExcludedGame_IsNotTouched() { }
```

For `VerifySlowdownOverLimit…`, give `GameCompressor` an internal constructor overload taking `Func<IReadOnlyList<string>, TimeSpan> coldRead` (tests use `InternalsVisibleTo`).

- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat: per-game compress/verify/restore pipeline with state`

---

### Task 9: CLI and real-machine run

**Files:**
- Create: `src/CryoSpace.Cli/CryoSpace.Cli.csproj` (`net10.0-windows`, `<ApplicationManifest>` with `requireAdministrator`), `src/CryoSpace.Cli/Program.cs`, `app.manifest`

**Interfaces:**
- Consumes: `SteamLocator`, `SafetyRules.LoadDefault`, `StateStore`, `GameCompressor`
- Produces (commands; `--max-slowdown` default 5, max 10; `<game>` = AppId or case-insensitive name substring):
  - `cryospace list` — table: AppId, name, size, last played, verdict, state.
  - `cryospace analyze <game> [--max-slowdown N]` — prints per-algorithm saving % and slowdown %, the choice, estimated GB saved, and the line "加载时间按文件读取速度估算 / Load time estimated from file read speed".
  - `cryospace compress <game>|--all [--max-slowdown N]`
  - `cryospace restore <game>|--all`
  - `cryospace status` — per game state, total GB saved.
  - Exit codes: 0 ok, 1 usage error, 2 game not found, 3 excluded/refused, 4 partial (files skipped).
  - Ctrl+C: finish the current file, save state `InProgress`, exit.

- [ ] **Step 1: Implement** with `System.CommandLine`-free hand parsing (no NuGet per Global Constraints).
- [ ] **Step 2: Build** `dotnet build -c Release` → 0 warnings, 0 errors. Full test run `dotnet test` → all PASS.
- [ ] **Step 3: Real run (elevated terminal), read-only first:** `cryospace list` then `cryospace analyze` on `Sid Meier's Civilization VI`, `NBA 2K27`, `The Farmer Was Replaced`, `Counter-Strike Global Offensive`.
  Expected: CS:GO shows `Excluded_FrequentUpdates` or anti-cheat; the others print four algorithm rows and a choice. Record the numbers.
- [ ] **Step 4: Real compress of one small game** (`The Farmer Was Replaced`), then launch it from Steam to confirm it runs, then `restore` and confirm `status` shows uncompressed. **Ask the user before compressing any large game.**
- [ ] **Step 5: Commit** `feat: CLI for list/analyze/compress/restore/status`
- [ ] **Step 6: Report to user** — table of measured saving % and slowdown % per game and algorithm. These are the first real numbers for the product's two core metrics.
