using System.Globalization;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;

namespace GuanlanDesktop.Controls;

/// <summary>Presentation preferences only; never contains source credentials or valuation data.</summary>
internal sealed record ChartDateRange(string Start, string End, bool FollowLatest = false, bool FollowStart = false)
{
    /// <summary>
    /// Restore against refreshed dates, not stale array offsets. Old preference files
    /// remain fixed ranges; only a recorded open-ended right edge follows new data.
    /// Explicit query end dates always take precedence over presentation preferences.
    /// </summary>
    public (int Left, int Right) Resolve(string[] dates, string? queryEnd)
    {
        if (dates.Length == 0) return (0, -1);
        int a = FollowStart ? 0 : Array.FindIndex(dates, day => string.CompareOrdinal(day, Start) >= 0);
        int b = FollowLatest && queryEnd is null ? dates.Length - 1
            : Array.FindLastIndex(dates, day => string.CompareOrdinal(day, End) <= 0);
        return a >= 0 && b >= a ? (a, b) : (0, dates.Length - 1);
    }
}
internal sealed record ChartQueryRange(string? Start, string? End);

internal sealed class ChartViewSettings
{
    public int Version { get; set; } = 2;
    public string Metric { get; set; } = "closePrice";
    public string Mode { get; set; } = "raw";
    public string Period { get; set; } = "10y";
    public string Perspective { get; set; } = "pit";
    public bool FillAreas { get; set; } = true;
    public bool ShowStrip { get; set; } = true;
    public bool ShowGaps { get; set; } = true;
    public bool ShowExtrema { get; set; } = true;
    public int RegimeFilter { get; set; }
    public bool LogScale { get; set; }
    public bool NaturalAxis { get; set; }
    public bool LightTheme { get; set; }
    public HashSet<string> HiddenSeries { get; set; } = [];
    public Dictionary<string, ChartDateRange> Ranges { get; set; } = new(StringComparer.Ordinal);
    // Null boundaries retain an open-ended query; zoom is stored only in Ranges.
    public Dictionary<string, ChartQueryRange> QueryRanges { get; set; } = new(StringComparer.Ordinal);

    /// <summary>
    /// Reset both persisted layers for one chart.  Clearing only QueryRanges
    /// still allows an old presentation viewport to reopen a historical slice,
    /// which makes a command labelled "all history" appear to do nothing.
    /// </summary>
    public void ResetToFullHistory(string code)
    {
        if (string.IsNullOrWhiteSpace(code)) return;
        Ranges.Remove(code);
        QueryRanges[code] = new(null, null);
    }

    public void Validate()
    {
        static void Choice(string value, params string[] allowed)
        { if (!allowed.Contains(value, StringComparer.Ordinal)) throw new JsonException("Invalid chart selection"); }
        if (Version != 2) throw new JsonException("Unsupported chart settings version");
        if (RegimeFilter < 0 || RegimeFilter > 5) throw new JsonException("Invalid regime filter");
        Choice(Metric, "closePrice", "peSource", "peTtm", "peLyr", "pb", "psTtm", "dividendYield", "compositePercentile");
        Choice(Mode, "raw", "percentile", "valuation_band", "price_state", "comparison");
        Choice(Period, "1y", "3y", "5y", "10y", "all");
        Choice(Perspective, "pit", "current");
        if (HiddenSeries is null || Ranges is null || QueryRanges is null
            || HiddenSeries.Count > ChartLegendSeries.All.Count || Ranges.Count > 1000 || QueryRanges.Count > 1000)
            throw new JsonException("Invalid chart collection");
        foreach (var key in HiddenSeries)
            if (!ChartLegendSeries.All.Contains(key, StringComparer.Ordinal))
                throw new JsonException("Invalid chart selection");
        foreach (var (code, range) in Ranges)
        {
            // This is a preference key, not an identity authorization decision.
            if (!Regex.IsMatch(code, @"^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$") || range is null
                || !DateOnly.TryParseExact(range.Start, "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out var a)
                || !DateOnly.TryParseExact(range.End, "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out var b)
                || a > b) throw new JsonException("Invalid chart range");
        }
        foreach (var (code, range) in QueryRanges)
        {
            static bool ValidDate(string? value) => value is null || DateOnly.TryParseExact(value,
                "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out _);
            if (!Regex.IsMatch(code, @"^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$") || range is null
                || !ValidDate(range.Start) || !ValidDate(range.End)
                || range.Start is not null && range.End is not null && string.CompareOrdinal(range.Start, range.End) > 0)
                throw new JsonException("Invalid chart query range");
        }
    }
}

/// <summary>
/// Coalesces wheel/drag changes; atomic same-directory replacement prevents partial JSON.
/// Flush on native window close so even the last interaction survives an immediate exit.
/// No database, network, scheduler or credential access.
/// </summary>
internal sealed class ChartSettingsStore : IDisposable
{
    private static readonly JsonSerializerOptions Options = new() { PropertyNamingPolicy = JsonNamingPolicy.CamelCase };
    private const int MaxBytes = 256 * 1024;
    private readonly string path;
    private readonly object gate = new();
    private readonly Timer timer;
    private string? pending, saved;
    private bool disposed;
    public bool LastWriteFailed { get; private set; }

    public ChartSettingsStore(string path)
    {
        this.path = Path.GetFullPath(path);
        timer = new Timer(_ => Flush(), null, Timeout.Infinite, Timeout.Infinite);
    }

    public ChartViewSettings Load()
    {
        lock (gate)
        {
            try
            {
                string json;
                if (pending is not null) json = pending;
                else
                {
                    if (!File.Exists(path) || new FileInfo(path).Length > MaxBytes) return new();
                    json = File.ReadAllText(path, Encoding.UTF8);
                }
                var settings = Parse(json);
                saved ??= json;
                return settings;
            }
            catch (Exception e) when (e is IOException or UnauthorizedAccessException or JsonException)
            { return new(); }
        }
    }

    internal static ChartViewSettings Parse(string json)
    {
        if (Encoding.UTF8.GetByteCount(json) > MaxBytes) throw new JsonException("Chart settings too large");
        using var doc = JsonDocument.Parse(json);
        if (doc.RootElement.ValueKind != JsonValueKind.Object) throw new JsonException("Object required");
        var settings = JsonSerializer.Deserialize<ChartViewSettings>(json, Options) ?? throw new JsonException("Object required");
        // The old four-key file has no version; property initializers migrate it to v2.
        settings.Validate();
        return settings;
    }

    public void Submit(ChartViewSettings settings)
    {
        settings.Validate();
        string json = JsonSerializer.Serialize(settings, Options);
        if (Encoding.UTF8.GetByteCount(json) > MaxBytes) throw new JsonException("Chart settings too large");
        lock (gate)
        {
            ObjectDisposedException.ThrowIf(disposed, this);
            if (json == pending || json == saved && pending is null) return;
            pending = json;
            timer.Change(250, Timeout.Infinite);
        }
    }

    public void Flush()
    {
        lock (gate)
        {
            if (disposed) return;
            timer.Change(Timeout.Infinite, Timeout.Infinite);
            if (pending is null) return;
            string temp = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
            try
            {
                Directory.CreateDirectory(Path.GetDirectoryName(path)!);
                using (var file = new FileStream(temp, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                {
                    var bytes = Encoding.UTF8.GetBytes(pending);
                    file.Write(bytes); file.Flush(true);
                }
                File.Move(temp, path, true);
                saved = pending; pending = null; LastWriteFailed = false;
            }
            catch (Exception e) when (e is IOException or UnauthorizedAccessException)
            { LastWriteFailed = true; }
            finally
            {
                try { if (File.Exists(temp)) File.Delete(temp); }
                catch (Exception e) when (e is IOException or UnauthorizedAccessException) { }
            }
        }
    }

    public void Dispose()
    {
        lock (gate) { if (disposed) return; Flush(); disposed = true; timer.Dispose(); }
    }
}
