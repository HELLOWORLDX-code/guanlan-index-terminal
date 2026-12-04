using System.Text.Json;
using GuanlanDesktop.Controls;

int checks = 0;
void Check(bool value, string message) { checks++; if (!value) throw new Exception(message); }

using var firstDoc = JsonDocument.Parse("""
{"tradeDate":"2024-01-02","closePrice":3567.89,"metricValue":11.2,"metricRawValue":11.2,
 "percentile":18.6,"compositePercentile":23.2,"statePercentile":23.2,
 "valuationDetailLevel":"明显低估","updatedAt":"2024-01-02T10:00:00Z","dataStatus":"normal",
 "missingReason":{"pe_ttm":"","pb":"different metric"},"pb":1.4}
""");
using var secondDoc = JsonDocument.Parse("""
{"tradeDate":"2024-01-03","closePrice":3600,"metricValue":null,"metricRawValue":-2.5,
 "percentile":null,"compositePercentile":30.1,"statePercentile":30.1,
 "valuationDetailLevel":"合理偏低","updatedAt":"2024-01-03T10:00:00Z","dataStatus":"pending",
 "missingReason":{"pe_ttm":"指数整体盈利为负，PE暂不适用"}}
""");

var first = ChartTooltipFacts.Read(firstDoc.RootElement, "pe_ttm");
var second = ChartTooltipFacts.Read(secondDoc.RootElement, "pe_ttm");
Check(first.TradeDate == "2024-01-02" && second.TradeDate == "2024-01-03", "hover date used latest fallback");
Check(first.ClosePrice == 3567.89 && second.ClosePrice == 3600, "close not bound to hovered row");
Check(first.MetricKey == "pe_ttm" && first.MetricValue == 11.2 && first.MetricValue != 1.4,
    "selected PE tooltip used PB or another field");
Check(first.Percentile == 18.6 && first.CompositePercentile == 23.2, "daily ranks not bound");
Check(second.MetricValue is null && second.MetricRawValue == -2.5, "invalid raw PE not preserved");
Check(second.MissingReason == "指数整体盈利为负，PE暂不适用", "daily missing reason lost");
Check(second.DataStatus == "pending" && second.UpdatedAt == "2024-01-03T10:00:00Z", "daily status not bound");

foreach (string invalid in new[] { "{}", "{\"tradeDate\":\"2024-02-30\"}", "{\"tradeDate\":42}" })
{
    using var document = JsonDocument.Parse(invalid);
    try { ChartTooltipFacts.Read(document.RootElement, "pe_ttm"); throw new Exception("invalid date accepted"); }
    catch (InvalidDataException) { checks++; }
}

Console.WriteLine($"PASS {checks} tooltip daily-row fact checks");
