using GuanlanDesktop.Controls;
using System.Text.Json;

int passed = 0;
void Check(bool value, string name) { if (!value) throw new Exception(name); passed++; Console.WriteLine("PASS " + name); }
void Reject(string json, string name)
{
    try { ChartSettingsStore.Parse(json); throw new Exception("Accepted: " + name); }
    catch (JsonException) { passed++; Console.WriteLine("PASS " + name); }
}
var directory = Path.Combine(Path.GetTempPath(), "guanlan-chart-settings-" + Guid.NewGuid().ToString("N"));
Directory.CreateDirectory(directory);
var path = Path.Combine(directory, "settings.json");
try
{
    using var store = new ChartSettingsStore(path);
    Check(store.Load().Perspective == "pit", "missing file defaults to PIT");
    Check(ChartLegendSeries.All.Count == 13
        && ChartLegendSeries.All.Contains("pe_source")
        && ChartLegendSeries.All.Contains("pe_lyr"),
        "legend exposes every persisted source and static PE series");
    Check(ChartLegendSeries.All.Select(ChartLegendSeries.Label).Distinct().Count() == 13
        && ChartLegendSeries.Label("closePrice") == "指数点位"
        && ChartLegendSeries.Label("dividend_yield") == "股息率",
        "legend presents unique Chinese financial labels instead of field keys");
    var overlay = new ChartViewSettings { Metric = "compositePercentile", Mode = "comparison",
        HiddenSeries = ["pe_source", "pe_lyr", "ps_ttm", "dividend_yield", "composite"] };
    store.Submit(overlay);
    Check(store.Load().HiddenSeries.Contains("pe_source") && store.Load().HiddenSeries.Contains("pe_lyr")
        && store.Load().Mode == "comparison", "all PE overlay selections persist without crash");
    var allHidden = new ChartViewSettings { HiddenSeries =
        ["closePrice", "q10", "q30", "q50", "q70", "q90", "pe_source", "pe_ttm", "pe_lyr", "pb", "ps_ttm", "dividend_yield", "composite"] };
    store.Submit(allHidden);
    Check(store.Load().HiddenSeries.Count == 13, "all thirteen legal legend states persist without crash");
    var legacy = ChartSettingsStore.Parse("{\"metric\":\"pb\",\"mode\":\"raw\",\"period\":\"5y\",\"perspective\":\"current\"}");
    Check(legacy.Version == 2 && legacy.Metric == "pb" && legacy.FillAreas && legacy.Ranges.Count == 0, "legacy four-key migration");
    Check(legacy.ShowGaps && legacy.ShowExtrema, "legacy defaults enable gaps and extrema");
    Check(legacy.RegimeFilter == 0, "legacy defaults to all regimes");
    Reject("{\"regimeFilter\":6}", "out of range regime filter");
    Reject("{\"regimeFilter\":-1}", "negative regime filter");
    Reject("{\"showExtrema\":\"true\"}", "invalid extrema boolean");
    Reject("null", "null document"); Reject("[]", "array document"); Reject("{", "malformed JSON");
    Reject("{\"version\":3}", "unknown schema");
    Reject("{\"metric\":\"fake\"}", "invalid metric");
    Reject("{\"period\":\"2y\"}", "invalid period");
    Reject("{\"perspective\":\"future\"}", "invalid perspective");
    Reject("{\"fillAreas\":\"true\"}", "invalid boolean type");
    Reject("{\"hiddenSeries\":null}", "null hidden series");
    Reject("{\"hiddenSeries\":[\"fake\"]}", "unknown hidden series");
    Reject("{\"ranges\":{\"000300.CSI\":{\"start\":\"2026-02-30\",\"end\":\"2026-03-02\"}}}", "impossible date");
    Reject("{\"ranges\":{\"000300.CSI\":{\"start\":\"2026-03-03\",\"end\":\"2026-03-02\"}}}", "reversed range");
    Reject("{\"ranges\":{\"../index\":{\"start\":\"2026-01-01\",\"end\":\"2026-02-02\"}}}", "invalid key");
    Reject(new string(' ', 262145), "bounded file size");
    Reject("{\"queryRanges\":null}", "null query ranges");
    Reject("{\"queryRanges\":{\"000300\":{\"start\":\"invalid\",\"end\":null}}}", "invalid query start");
    Reject("{\"queryRanges\":{\"000300\":{\"start\":\"2026-08-30\",\"end\":\"2026-08-01\"}}}", "reversed query range");
    Check(legacy.QueryRanges.Count == 0, "old preference file has no inferred query window");
    legacy.Ranges["000300"] = new("2008-05-05", "2021-02-18");
    legacy.QueryRanges["000300"] = new("2008-05-05", "2021-02-18");
    legacy.ResetToFullHistory("000300");
    Check(!legacy.Ranges.ContainsKey("000300")
        && legacy.QueryRanges["000300"] == new ChartQueryRange(null, null),
        "restore all history clears query and viewport together");
    string[] refreshedDates = ["2026-08-19", "2026-08-20", "2026-08-21", "2026-08-24", "2026-08-25"];
    var fullView = new ChartDateRange("2026-08-20", "2026-08-21", true, true);
    Check(fullView.Resolve(refreshedDates, null) == (0, 4), "full history includes new and backfilled dates");
    Check(new ChartDateRange("2026-08-20", "2026-08-21", true).Resolve(refreshedDates, null) == (1, 4), "latest-follow extends end without moving selected start");
    Check(new ChartDateRange("2026-08-20", "2026-08-21").Resolve(refreshedDates, null) == (1, 2), "manual historical range remains fixed");
    Check(fullView.Resolve(refreshedDates, "2026-08-21") == (0, 2), "explicit query end disables latest-follow");
    Check(fullView.Resolve([], null) == (0, -1), "empty refresh is safe");
    Check(fullView.Resolve(["2026-08-20"], null) == (0, 0), "single day refresh is safe");
    Check(new ChartDateRange("2020-01-01", "2020-01-02").Resolve(refreshedDates, null) == (0, 4), "nonoverlapping legacy range safely resets");
    var oldRange = ChartSettingsStore.Parse("{\"ranges\":{\"000300\":{\"start\":\"2026-08-20\",\"end\":\"2026-08-21\"}}}").Ranges["000300"];
    Check(!oldRange.FollowLatest && !oldRange.FollowStart, "legacy range never invents follow intent");
    Reject("{\"ranges\":{\"000300\":{\"start\":\"2026-08-20\",\"end\":\"2026-08-21\",\"followLatest\":\"true\"}}}", "follow flag must be a boolean");
    legacy.FillAreas = false; legacy.ShowStrip = false; legacy.NaturalAxis = true;
    legacy.ShowGaps = false; legacy.ShowExtrema = false;
    legacy.RegimeFilter = 3;
    legacy.LightTheme = true; legacy.LogScale = true; legacy.HiddenSeries = ["q10", "pb"];
    legacy.Ranges["000300.CSI"] = new("2025-01-02", "2026-08-28", true, true);
    legacy.Ranges["000905.CSI"] = new("2024-01-02", "2025-08-28");
    legacy.QueryRanges["000300.CSI"] = new(null, null);
    legacy.QueryRanges["000905.CSI"] = new("2020-01-01", null);
    store.Submit(legacy);
    Check(store.Load().Ranges.Count == 2, "pending snapshot visible before disk flush");
    store.Flush();
    using (var reopened = new ChartSettingsStore(path))
    {
        var read = reopened.Load();
        Check(read.Metric == "pb" && read.Period == "5y" && read.Perspective == "current", "selection roundtrip");
        Check(!read.FillAreas && !read.ShowStrip && read.LogScale && read.NaturalAxis && read.LightTheme, "five toggle roundtrip");
        Check(!read.ShowGaps && !read.ShowExtrema, "gaps and extrema roundtrip");
        Check(read.RegimeFilter == 3, "regime filter roundtrip");
        Check(read.HiddenSeries.SetEquals(["q10", "pb"]), "legend roundtrip");
        Check(read.Ranges["000300.CSI"].Start == "2025-01-02" && read.Ranges["000905.CSI"].End == "2025-08-28", "per-index ranges roundtrip");
        Check(read.Ranges["000300.CSI"].FollowLatest && read.Ranges["000300.CSI"].FollowStart
            && !read.Ranges["000905.CSI"].FollowLatest, "per-index follow intent roundtrip remains isolated");
        Check(read.QueryRanges["000300.CSI"] == new ChartQueryRange(null, null), "all-history query survives alongside zoom");
        Check(read.QueryRanges["000905.CSI"] == new ChartQueryRange("2020-01-01", null), "open-ended per-index query survives");
    }
    string before = File.ReadAllText(path);
    legacy.Period = "bad";
    try { store.Submit(legacy); throw new Exception("Invalid candidate accepted"); } catch (JsonException) { }
    store.Flush(); Check(File.ReadAllText(path) == before, "invalid candidate leaves previous file untouched");
    legacy.Period = "10y";
    store.Submit(legacy); legacy.Period = "1y"; store.Submit(legacy); store.Flush();
    Check(ChartSettingsStore.Parse(File.ReadAllText(path)).Period == "1y", "last interaction wins coalescing");
    Check(Directory.GetFiles(directory, "*.tmp").Length == 0, "atomic replacement leaves no temp files");
    legacy.Period = "3y"; store.Submit(legacy);
    Thread.Sleep(500);
    Check(ChartSettingsStore.Parse(File.ReadAllText(path)).Period == "3y", "automatic debounce flush");
    var stamp = File.GetLastWriteTimeUtc(path); store.Submit(legacy); store.Flush();
    Check(File.GetLastWriteTimeUtc(path) == stamp, "unchanged draw does not rewrite file");
    using (var disposeStore = new ChartSettingsStore(Path.Combine(directory, "exit.json")))
        disposeStore.Submit(legacy);
    Check(File.Exists(Path.Combine(directory, "exit.json")), "immediate close flushes pending settings");
    File.WriteAllText(path, "{");
    using var corrupt = new ChartSettingsStore(path);
    Check(corrupt.Load().Metric == "closePrice", "corrupt file safely defaults");
    Check(File.ReadAllText(path) == "{", "read alone never overwrites corrupt file");
    Console.WriteLine($"{passed} tests passed");
}
finally
{
    // The exact GUID-owned scratch directory contains only these test preference files.
    Directory.Delete(directory, true);
}
