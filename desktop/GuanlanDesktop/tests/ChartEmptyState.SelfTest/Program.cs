using GuanlanDesktop.Controls;

int passed = 0;
void Check(bool value, string name) { if (!value) throw new Exception(name); passed++; }

var pit = ChartEmptyState.Resolve(true, true, 2, 60, "point_in_time", "valuation_band");
Check(pit.Title == "当时估值样本不足" && pit.Detail.Contains("2 / 60") && pit.ActionKind == "current",
    "PIT short sample is explicit and offers current perspective");
var current = ChartEmptyState.Resolve(true, true, 20, 60, "current", "percentile");
Check(current.Title.StartsWith("历史样本不足") && current.ActionKind == "raw",
    "current short sample offers raw values");
var raw = ChartEmptyState.Resolve(true, false, 0, 60, "point_in_time", "raw");
Check(raw.ActionKind == "raw" && !raw.Title.Contains("样本不足"), "raw mode is never called a percentile failure");
var elsewhere = ChartEmptyState.Resolve(false, true, 0, 60, "current", "valuation_band");
Check(elsewhere.ActionKind == "locate", "available dates can be located");
var missing = ChartEmptyState.Resolve(false, false, 0, 60, "current", "valuation_band");
Check(missing.ActionKind == "close", "missing metric falls back to index points");

Console.WriteLine($"PASS {passed} chart empty-state checks");
