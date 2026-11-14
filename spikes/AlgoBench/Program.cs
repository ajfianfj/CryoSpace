// THROWAWAY SPIKE — measures WOF algorithm saving vs cold-read slowdown on a sample of real game files.
// Game files are only READ. All copies live under <workRoot> and are deleted at the end.
// Usage: AlgoBench <gameDir> <workRoot> <capMB> <label>
using System.Diagnostics;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;

if (args.Length < 4) { Console.WriteLine("usage: AlgoBench <gameDir> <workRoot> <capMB> <label>"); return 1; }
string gameDir = args[0], workRoot = Path.Combine(args[1], ".cryobench-" + args[3]);
long cap = long.Parse(args[2]) * 1024 * 1024;
const long ChunkMax = 64L << 20;   // larger files contribute a 64 MiB slice from a random offset
var skipExt = new HashSet<string>(StringComparer.OrdinalIgnoreCase) {
    ".mp4",".webm",".bik",".bk2",".usm",".mkv",".avi",".jpg",".jpeg",".png",".ogg",".mp3",".opus",".wem",".bnk",
    ".zip",".7z",".rar",".gz",".xz",".zst",".cab",".pak",".utoc",".ucas",".vhdx",".vhd",".db",".sqlite" };

var all = new DirectoryInfo(gameDir).EnumerateFiles("*", new EnumerationOptions { RecurseSubdirectories = true, IgnoreInaccessible = true, AttributesToSkip = 0 }).ToList();
long total = all.Sum(f => f.Length);
var eligible = all.Where(f => f.Length >= 4096 && !skipExt.Contains(f.Extension)).ToList();
long eligibleBytes = eligible.Sum(f => f.Length);
Console.WriteLine($"[{args[3]}] game {total / 1e9:F2} GB, {all.Count} files; eligible {eligibleBytes / 1e9:F2} GB ({100.0 * eligibleBytes / total:F0}%)");

// Size-weighted random sample: pick files with probability ~ size, until cap.
var rng = new Random(42);
var picks = new List<(FileInfo f, long off, long len)>();
long got = 0;
foreach (var f in eligible.OrderByDescending(f => (double)f.Length * rng.NextDouble()))
{
    if (got >= cap) break;
    long len = Math.Min(f.Length, ChunkMax);
    long off = f.Length > ChunkMax ? (long)(rng.NextDouble() * (f.Length - ChunkMax)) & ~4095L : 0;
    picks.Add((f, off, len)); got += len;
}

if (Directory.Exists(workRoot)) Directory.Delete(workRoot, true);
var baseDir = Directory.CreateDirectory(workRoot).FullName;
var copies = new List<string>();
var buf = new byte[1 << 20];
int i = 0;
foreach (var (f, off, len) in picks)
{
    var dst = Path.Combine(baseDir, $"{i++:D4}{f.Extension}");
    using var src = new FileStream(f.FullName, FileMode.Open, FileAccess.Read, FileShare.ReadWrite);
    using var o = new FileStream(dst, FileMode.CreateNew);
    src.Seek(off, SeekOrigin.Begin);
    long left = len;
    while (left > 0) { int n = src.Read(buf, 0, (int)Math.Min(buf.Length, left)); if (n <= 0) break; o.Write(buf, 0, n); left -= n; }
    copies.Add(dst);
}
long sampleBytes = copies.Sum(c => new FileInfo(c).Length);
Console.WriteLine($"  sample {copies.Count} files, {sampleBytes / 1e6:F0} MB at {workRoot}");

try
{
    var warm = Measure(copies, cold: false);
    warm = Measure(copies, cold: false);
    var baseCold = Median(() => Measure(copies, cold: true));
    Console.WriteLine($"  baseline cold read {baseCold.TotalMilliseconds:F0} ms ({sampleBytes / 1e6 / baseCold.TotalSeconds:F0} MB/s); warm {warm.TotalMilliseconds:F0} ms -> cache bypass {(baseCold > warm * 1.3 ? "OK" : "SUSPECT")}");
    Console.WriteLine("  algo       saving   read ms   slowdown  compress MB/s");
    foreach (var (name, alg) in new[] { ("XPRESS4K", 0u), ("XPRESS8K", 2u), ("XPRESS16K", 3u), ("LZX", 1u) })
    {
        var sw = Stopwatch.StartNew();
        Parallel.ForEach(copies, new ParallelOptions { MaxDegreeOfParallelism = Environment.ProcessorCount / 2 }, c => Wof.Compress(c, alg));
        sw.Stop();
        long onDisk = copies.Sum(Wof.SizeOnDisk);
        var t = Median(() => Measure(copies, cold: true));
        double saving = 1 - (double)onDisk / sampleBytes, slow = (t - baseCold) / baseCold;
        Console.WriteLine($"  {name,-10} {saving * 100,5:F1}%  {t.TotalMilliseconds,8:F0}  {slow * 100,7:+0.0;-0.0}%   {sampleBytes / 1e6 / sw.Elapsed.TotalSeconds,8:F0}");
        foreach (var c in copies) Wof.Decompress(c);
    }
}
finally { Directory.Delete(workRoot, true); }
return 0;

static TimeSpan Median(Func<TimeSpan> f) { var r = new[] { f(), f(), f() }; Array.Sort(r); return r[1]; }

static TimeSpan Measure(List<string> files, bool cold)
{
    var sw = Stopwatch.StartNew();
    int par = int.Parse(Environment.GetEnvironmentVariable("BENCH_PAR") ?? "1");
    Parallel.ForEach(files, new ParallelOptions { MaxDegreeOfParallelism = par }, p => Wof.ReadAll(p, cold));
    return sw.Elapsed;
}

static unsafe class Wof
{
    const uint GENERIC_READ = 0x80000000, GENERIC_WRITE = 0x40000000, OPEN_EXISTING = 3;
    const uint FILE_FLAG_NO_BUFFERING = 0x20000000, FILE_FLAG_SEQUENTIAL_SCAN = 0x08000000;
    const uint FSCTL_DELETE_EXTERNAL_BACKING = 0x00090314;

    [StructLayout(LayoutKind.Sequential)] struct WOF_FILE_COMPRESSION_INFO_V1 { public uint Algorithm; public uint Flags; }

    [DllImport("wofutil.dll")] static extern int WofSetFileDataLocation(SafeFileHandle h, uint provider, ref WOF_FILE_COMPRESSION_INFO_V1 info, uint len);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern SafeFileHandle CreateFileW(string name, uint access, uint share, IntPtr sa, uint disp, uint flags, IntPtr tmpl);
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool ReadFile(SafeFileHandle h, byte* buf, uint n, out uint read, IntPtr ov);
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool DeviceIoControl(SafeFileHandle h, uint code, IntPtr i, uint il, IntPtr o, uint ol, out uint ret, IntPtr ov);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)] static extern uint GetCompressedFileSizeW(string name, out uint high);

    public static void Compress(string path, uint alg)
    {
        using var h = CreateFileW(path, GENERIC_READ | GENERIC_WRITE, 0, IntPtr.Zero, OPEN_EXISTING, 0, IntPtr.Zero);
        if (h.IsInvalid) throw new IOException($"open {path}: {Marshal.GetLastWin32Error()}");
        var info = new WOF_FILE_COMPRESSION_INFO_V1 { Algorithm = alg };
        int hr = WofSetFileDataLocation(h, 2, ref info, (uint)sizeof(WOF_FILE_COMPRESSION_INFO_V1));
        if (hr != 0 && hr != unchecked((int)0x80070158)) throw new IOException($"wof {path}: 0x{hr:X8}"); // 0x158 = not beneficial
    }

    public static void Decompress(string path)
    {
        using var h = CreateFileW(path, GENERIC_READ | GENERIC_WRITE, 0, IntPtr.Zero, OPEN_EXISTING, 0, IntPtr.Zero);
        DeviceIoControl(h, FSCTL_DELETE_EXTERNAL_BACKING, IntPtr.Zero, 0, IntPtr.Zero, 0, out _, IntPtr.Zero);
    }

    public static long SizeOnDisk(string path) { uint lo = GetCompressedFileSizeW(path, out uint hi); return ((long)hi << 32) | lo; }

    static readonly ThreadLocal<IntPtr> Buf = new(() => (IntPtr)NativeMemory.AlignedAlloc(1 << 20, 4096));
    public static void ReadAll(string path, bool cold)
    {
        using var h = CreateFileW(path, GENERIC_READ, 1, IntPtr.Zero, OPEN_EXISTING, (cold ? FILE_FLAG_NO_BUFFERING : 0) | FILE_FLAG_SEQUENTIAL_SCAN, IntPtr.Zero);
        if (h.IsInvalid) throw new IOException($"open {path}: {Marshal.GetLastWin32Error()}");
        byte* b = (byte*)Buf.Value;
        while (ReadFile(h, b, 1 << 20, out uint n, IntPtr.Zero) && n > 0) { }
    }
}
