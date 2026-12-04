using GuanlanDesktop.Services;
using System.Text.Json;
var evidencePath = args.Length == 1 ? args[0] : Path.Combine(AppContext.BaseDirectory, "..", "..", "..");
var profile = File.ReadAllBytes(Path.Combine(evidencePath, "profile.json"));
var pdf = File.ReadAllBytes(Path.Combine(evidencePath, "000300factsheet.pdf"));
int count = 0;
void Check(bool ok, string name) { if (!ok) throw new Exception(name); count++; Console.WriteLine("PASS " + name); }
var facts = OfficialFactsheet.Parse(profile, pdf);
Check(facts.LaunchDate == "2005-04-08", "launch is distinct from earliest price");
Check(facts.AsOf == "2026-07-31", "dated source not today");
var sectors = facts.Data.GetProperty("sectors").EnumerateArray().ToArray();
Check(sectors.Length == 11 && Math.Abs(sectors.Sum(r=>r.GetProperty("weight").GetDouble()) - 100) < 0.15, "sector weights cover whole index within rounding");
var holdings = facts.Data.GetProperty("topHoldings").EnumerateArray().ToArray();
Check(holdings.Length == 10, "partial holdings explicitly ten");
Check(holdings.Select(r=>r.GetProperty("code").GetString()).Distinct().Count() == 10, "unique holding codes");
Check(Math.Abs(holdings.Sum(r=>r.GetProperty("weight").GetDouble()) - 23.77) < 0.001, "top ten total matches source");
var csi500 = OfficialFactsheet.Load("000905") ?? throw new Exception("CSI500 facts not loaded");
Check(csi500.LaunchDate == "2007-01-15" && csi500.AsOf == "2026-07-31", "CSI500 identity and dated facts");
var csi500Sectors = csi500.Data.GetProperty("sectors").EnumerateArray().ToArray();
Check(csi500Sectors.Length == 11 && Math.Abs(csi500Sectors.Sum(r=>r.GetProperty("weight").GetDouble()) - 99.8) < 0.01, "CSI500 sector weights match source rounding");
Check(Math.Abs(csi500.Data.GetProperty("topHoldings").EnumerateArray().Sum(r=>r.GetProperty("weight").GetDouble()) - 9.12) < 0.001, "CSI500 top ten total matches source");
var sse50 = OfficialFactsheet.Load("000016") ?? throw new Exception("SSE50 facts not loaded");
Check(sse50.LaunchDate == "2004-01-02" && sse50.AsOf == "2026-07-31", "SSE50 identity and dated facts");
Check(Math.Abs(sse50.Data.GetProperty("sectors").EnumerateArray().Sum(r=>r.GetProperty("weight").GetDouble()) - 100) < 0.01, "SSE50 sector weights match source");
Check(Math.Abs(sse50.Data.GetProperty("topHoldings").EnumerateArray().Sum(r=>r.GetProperty("weight").GetDouble()) - 45.96) < 0.001, "SSE50 top ten total matches source");
var dividendIndex = OfficialFactsheet.Load("000922") ?? throw new Exception("CSI Dividend facts not loaded");
Check(dividendIndex.LaunchDate == "2008-05-26" && dividendIndex.AsOf == "2026-07-31", "CSI Dividend identity and dated facts");
Check(dividendIndex.Data.GetProperty("fundamentals").GetProperty("peTtm").ValueKind == JsonValueKind.Null
    && dividendIndex.Data.GetProperty("fundamentals").GetProperty("pb").ValueKind == JsonValueKind.Null
    && Math.Abs(dividendIndex.Data.GetProperty("fundamentals").GetProperty("dividendYieldPercent").GetDouble() - 4.15) < 0.001,
    "CSI Dividend preserves unavailable PE and PB while retaining dividend yield");
Check(Math.Abs(dividendIndex.Data.GetProperty("sectors").EnumerateArray().Sum(r=>r.GetProperty("weight").GetDouble()) - 100) < 0.01, "CSI Dividend sector weights match source rounding");
Check(Math.Abs(dividendIndex.Data.GetProperty("topHoldings").EnumerateArray().Sum(r=>r.GetProperty("weight").GetDouble()) - 18.94) < 0.001, "CSI Dividend top ten total matches source");
var csi1000 = OfficialFactsheet.Load("000852") ?? throw new Exception("CSI1000 facts not loaded");
Check(csi1000.LaunchDate == "2014-10-17" && csi1000.AsOf == "2026-07-31", "CSI1000 identity and dated facts");
Check(Math.Abs(csi1000.Data.GetProperty("fundamentals").GetProperty("peTtm").GetDouble() - 29.95) < 0.001
    && Math.Abs(csi1000.Data.GetProperty("fundamentals").GetProperty("pb").GetDouble() - 2.17) < 0.001
    && Math.Abs(csi1000.Data.GetProperty("fundamentals").GetProperty("dividendYieldPercent").GetDouble() - 1.06) < 0.001,
    "CSI1000 dated fundamentals match source");
Check(Math.Abs(csi1000.Data.GetProperty("sectors").EnumerateArray().Sum(r=>r.GetProperty("weight").GetDouble()) - 100) < 0.01, "CSI1000 sector weights match source rounding");
Check(Math.Abs(csi1000.Data.GetProperty("topHoldings").EnumerateArray().Sum(r=>r.GetProperty("weight").GetDouble()) - 4.53) < 0.001, "CSI1000 top ten total matches source");
var star50 = OfficialFactsheet.Load("000688") ?? throw new Exception("STAR50 facts not loaded");
Check(star50.LaunchDate == "2020-07-23" && star50.AsOf == "2026-07-31", "STAR50 identity and dated facts");
Check(star50.BaseDate == "2019-12-31" && star50.BaseValue == 1000 && star50.SampleCount == 50
    && star50.Rebalance == "每季度" && star50.SectorCount == 6 && star50.TopHoldingCount == 10,
    "STAR50 profile metadata is index specific");
Check(Math.Abs(star50.Data.GetProperty("fundamentals").GetProperty("peTtm").GetDouble() - 77.94) < 0.001
    && Math.Abs(star50.Data.GetProperty("fundamentals").GetProperty("pb").GetDouble() - 7.45) < 0.001
    && Math.Abs(star50.Data.GetProperty("fundamentals").GetProperty("dividendYieldPercent").GetDouble() - 0.25) < 0.001,
    "STAR50 dated fundamentals match source");
Check(Math.Abs(star50.Data.GetProperty("sectors").EnumerateArray().Sum(r=>r.GetProperty("weight").GetDouble()) - 99.8) < 0.01, "STAR50 sector weights match source rounding");
Check(Math.Abs(star50.Data.GetProperty("topHoldings").EnumerateArray().Sum(r=>r.GetProperty("weight").GetDouble()) - 58.43) < 0.001, "STAR50 top ten total matches source");
var csiA500 = OfficialFactsheet.Load("000510") ?? throw new Exception("CSI A500 facts not loaded");
Check(csiA500.LaunchDate == "2024-09-23" && csiA500.AsOf == "2026-07-31", "CSI A500 identity and dated facts");
Check(Math.Abs(csiA500.Data.GetProperty("fundamentals").GetProperty("peTtm").GetDouble() - 16.23) < 0.001
    && Math.Abs(csiA500.Data.GetProperty("fundamentals").GetProperty("pb").GetDouble() - 1.60) < 0.001
    && Math.Abs(csiA500.Data.GetProperty("fundamentals").GetProperty("dividendYieldPercent").GetDouble() - 1.88) < 0.001,
    "CSI A500 dated fundamentals match source");
Check(Math.Abs(csiA500.Data.GetProperty("sectors").EnumerateArray().Sum(r=>r.GetProperty("weight").GetDouble()) - 100) < 0.01, "CSI A500 sector weights match source");
Check(Math.Abs(csiA500.Data.GetProperty("topHoldings").EnumerateArray().Sum(r=>r.GetProperty("weight").GetDouble()) - 20.97) < 0.001, "CSI A500 top ten total matches source");
Check(OfficialFactsheet.Load("399006") is null, "unreviewed index has no facts");
Check(OfficialFactsheet.Load(null) is null, "empty identity has no facts");
var dividendBytes = File.ReadAllBytes(Path.Combine(evidencePath, "dividend-snapshot.json"));
var dividend = facts.ParseDividend(dividendBytes, new DateOnly(2026, 8, 31));
Check(dividend.AsOf == "2026-07-31" && dividend.Percent == 2.23, "reviewed monthly dividend retains date and percent unit");
Check(OfficialFactsheet.LoadDividend("000905") is null, "other index cannot receive dividend snapshot");
Check(OfficialFactsheet.LoadDividend("000300.CSI") is null, "unrecognized alias fails closed");
try { facts.ParseDividend(dividendBytes, new DateOnly(2026, 7, 30)); throw new Exception("future snapshot accepted"); } catch(JsonException){count++;}
foreach (var (before, after) in new[] { ("2.23", "9.99"), ("2026-07-31", "2026-08-31"),
    ("not_specified", "TTM"), ("\"dailySeriesEligible\": false", "\"dailySeriesEligible\": true"),
    ("\"valuationEligible\": false", "\"valuationEligible\": true"), ("percent", "ratio"), ("000300", "000905") })
{
    var altered = System.Text.Encoding.UTF8.GetBytes(System.Text.Encoding.UTF8.GetString(dividendBytes).Replace(before, after));
    try { facts.ParseDividend(altered, new DateOnly(2026, 8, 31)); throw new Exception("changed snapshot accepted"); } catch(JsonException){count++;}
}
var changed = (byte[])profile.Clone(); changed[10] ^= 1;
try { OfficialFactsheet.Parse(changed,pdf); throw new Exception("changed profile accepted"); } catch(JsonException){count++;}
changed = (byte[])pdf.Clone(); changed[20] ^= 1;
try { OfficialFactsheet.Parse(profile,changed); throw new Exception("changed PDF accepted"); } catch(JsonException){count++;}
Console.WriteLine($"{count} checks passed");
Check(OfficialFactsheet.LoadMonthlyMetric("000922", "dividendYieldPercent") is { Value: 4.15, Unit: "%", AsOf: "2026-07-31" }, "dividend index monthly value stays independently dated");
Check(OfficialFactsheet.LoadMonthlyMetric("000922", "peTtm") is null, "missing monthly PE remains hidden");
Check(OfficialFactsheet.LoadMonthlyMetric("000300", "dividendYieldPercent") is { Value: 2.23 }, "reviewed standalone dividend preserved");
Check(OfficialFactsheet.LoadMonthlyMetric("930903", "pb") is null, "unrecognized identity cannot receive monthly metrics");
Check(OfficialFactsheet.LoadMonthlyMetric("000300", "roe") is null, "monthly adapter never invents ROE");
