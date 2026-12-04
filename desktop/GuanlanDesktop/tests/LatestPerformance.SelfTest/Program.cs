using System.Text.Json;
using GuanlanDesktop.Services;

int checks = 0;
void Check(bool value) { if (!value) throw new Exception("latest performance regression"); checks++; }
var payload = JsonDocument.Parse("""
{"latestPerformance":{"tradeDate":"2026-08-31","previousTradingDay":{"comparisonDate":"2026-08-28","comparisonClose":4200,"returnPercent":1.25},"oneMonth":{"comparisonDate":"2026-07-31","comparisonClose":4300,"returnPercent":-2.5},"oneYear":null,"oneYearRange":{"startDate":"2025-09-01","lowDate":"2025-09-15","lowClose":3000,"highDate":"2026-08-20","highClose":5000,"positionPercent":72.5,"riseFromLowPercent":50,"drawdownFromHighPercent":-10}}}
""").RootElement;
var items = LatestPerformanceSnapshot.Read(payload, "2026-08-31");
Check(items.Count == 2);
Check(items[0] is { Key: "previousTradingDay", Label: "当日", ComparisonDate: "2026-08-28", ComparisonClose: 4200, ReturnPercent: 1.25 });
Check(items[1].ReturnPercent == -2.5);
Check(LatestPerformanceSnapshot.ReadYearRange(payload, "2026-08-31") is { LowClose: 3000, HighClose: 5000, PositionPercent: 72.5, RiseFromLowPercent: 50, DrawdownFromHighPercent: -10 });
Check(LatestPerformanceSnapshot.Read(payload, "2026-08-30").Count == 0);
Check(LatestPerformanceSnapshot.ReadYearRange(payload, "2026-08-30") is null);
foreach (var invalid in new[] { "{}", "{\"latestPerformance\":null}",
    "{\"latestPerformance\":{\"tradeDate\":\"2026-08-31\",\"oneMonth\":{\"comparisonDate\":\"2026-09-01\",\"returnPercent\":3}}}" })
    Check(LatestPerformanceSnapshot.Read(JsonDocument.Parse(invalid).RootElement, "2026-08-31").Count == 0);
Console.WriteLine($"{checks} latest performance checks passed");
