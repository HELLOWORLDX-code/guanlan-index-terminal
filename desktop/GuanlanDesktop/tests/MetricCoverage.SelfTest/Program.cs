using System.Text.Json;
using GuanlanDesktop.Controls;
int checks = 0;
void Check(bool valid) { if (!valid) throw new Exception("coverage regression"); checks++; }
string Payload(int available, int observed, string first = "2026-08-27", string last = "2026-08-28") =>
    JsonSerializer.Serialize(new { dataCompleteness = new { metricCoverage = new { pb = new {
        availableDays = available, observedPriceDays = observed, firstAvailableDate = first, latestAvailableDate = last } } } });
IReadOnlyList<MetricCoverageRow> Read(string json) => ChartMetricCoverage.Read(JsonDocument.Parse(json).RootElement);
var row = Read(Payload(2, 4))[0];
Check(row.Percent == 50 && row.Available == 2 && row.Observed == 4);
Check(Read(Payload(0, 4, "", ""))[0].Percent == 0);
Check(Read(Payload(0, 0, "", ""))[0].Percent is null);
Check(Read("{}").Count == 0);
const string allFields = """
{"dataCompleteness":{"metricCoverage":{"pe_source":{"availableDays":1,"observedPriceDays":2,"firstAvailableDate":"2026-08-27","latestAvailableDate":"2026-08-27"},"pe_ttm":{"availableDays":1,"observedPriceDays":2,"firstAvailableDate":"2026-08-27","latestAvailableDate":"2026-08-27"},"pe_lyr":{"availableDays":0,"observedPriceDays":2,"firstAvailableDate":null,"latestAvailableDate":null},"pb":{"availableDays":2,"observedPriceDays":2,"firstAvailableDate":"2026-08-27","latestAvailableDate":"2026-08-28"},"earnings_yield":{"availableDays":1,"observedPriceDays":2,"firstAvailableDate":"2026-08-27","latestAvailableDate":"2026-08-27"},"ps_ttm":{"availableDays":0,"observedPriceDays":2,"firstAvailableDate":null,"latestAvailableDate":null},"dividend_yield":{"availableDays":0,"observedPriceDays":2,"firstAvailableDate":null,"latestAvailableDate":null}}}}
""";
var all = Read(allFields);
Check(all.Count == 7 && all.Select(item => item.Key).SequenceEqual(new[] { "pe_source", "pe_ttm", "pe_lyr", "pb", "earnings_yield", "ps_ttm", "dividend_yield" }));
foreach (var bad in new[] { Payload(5,4), Payload(-1,4), Payload(1,4,"bad"), Payload(1,4,"2026-08-29") })
{ try { Read(bad); throw new Exception("invalid coverage accepted"); } catch (InvalidDataException) { checks++; } }
if (args.Contains("--stdin"))
{
    var real = Read(Console.In.ReadToEnd());
    Check(real.Count == 7);
    foreach (var item in real) Console.WriteLine($"{item.Key}: {item.Available}/{item.Observed}; {item.First}..{item.Last}");
}
Console.WriteLine($"{checks} coverage checks passed");
