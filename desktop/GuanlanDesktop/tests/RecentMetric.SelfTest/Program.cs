using System.Text.Json;
using System.Text.Json.Nodes;
using GuanlanDesktop.Services;

const string json = """
{"latestObservation":{"tradeDate":"2026-09-04","closePrice":4548.05,"peTtm":null,"pb":null},
 "latestResearch":{"tradeDate":"2026-09-04","rawValues":{}},
 "latestMetricResearch":{"pe_ttm":{"tradeDate":"2026-09-01","values":{"pe_ttm":13.83},"percentiles":{"pe_ttm":58.2},"sampleCounts":{"pe_ttm":5201},"calculationMode":"current","percentilePeriod":"all"}},
 "thresholdConfig":{"minSamples":250,"levels":[{"ceiling":30,"label":"偏低"},{"ceiling":70,"label":"合理"},{"ceiling":100,"label":"偏高"}]}}
""";
int checks = 0;
void Check(bool condition, string label) { checks++; if (!condition) throw new Exception(label); }
JsonElement Sample(Action<JsonObject>? edit = null)
{
    var node = JsonNode.Parse(json)!.AsObject(); edit?.Invoke(node); return JsonSerializer.SerializeToElement(node);
}
var today = new DateOnly(2026,9,5);
RecentMetricPresentation? Read(JsonElement r) => RecentMetricPresentation.Read(r, "peTtm", "pe_ttm", today);
var response = Sample();
var prior = Read(response)!;
Check(prior.Value == 13.83 && prior.Date == "2026-09-01", "dated historical reference");
Check(prior.Rank?.Percentile == 58.2 && prior.Rank.State == "合理", "same-date rank");
Check(RecentMetricPresentation.Read(response,"closePrice","close",today)?.Value == 4548.05, "current close");
Check(RecentMetricPresentation.Read(response,"pb","pb",today) is null, "no manufactured PB");
Check(Read(Sample(n => n["latestObservation"]!["peTtm"] = -1)) is null, "invalid current no fallback");
Check(Read(Sample(n => n["latestResearch"]!["rawValues"]!["pe_ttm"] = -10)) is null, "sanitized negative no fallback");
Check(Read(Sample(n => n["latestMetricResearch"]!["pe_ttm"]!["tradeDate"] = "2026-09-06")) is null, "future reference rejected");
Check(Read(Sample(n => n["latestMetricResearch"]!["pe_ttm"]!["tradeDate"] = "2026-09-04")) is null, "no conflicting same-day reference");
Check(Read(Sample(n => n["latestObservation"]!["tradeDate"] = "2026-09-06")) is null, "future market rejected");
Check(Read(Sample(n => n["latestMetricResearch"]!["pe_ttm"]!["sampleCounts"]!["pe_ttm"] = 5))?.Rank is null, "insufficient history no rank");
Check(Read(Sample(n => n["latestMetricResearch"]!["pe_ttm"]!["calculationMode"] = "pit"))?.Rank is null, "wrong basis no rank");
Check(Read(Sample(n => n.Remove("thresholdConfig")))?.Value == 13.83, "missing threshold retains raw metric");
Check(RecentMetricPresentation.Read(response,"earningsYield","earnings_yield",today) is null, "no cross-date derived yield");
Check(Read(Sample(n => n["latestObservation"]!["peTtm"] = 15))?.Date == "2026-09-04", "current metric wins");
Console.WriteLine($"PASS: {checks} dated-metric checks");
