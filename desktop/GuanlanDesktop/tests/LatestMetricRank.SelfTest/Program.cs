using System.Text.Json;
using System.Text.Json.Nodes;
using GuanlanDesktop.Services;
const string json = """
{"latestResearch":{"tradeDate":"2026-08-31","calculationMode":"current","percentilePeriod":"all","values":{"pb":1.45},"percentiles":{"pb":31.2},"sampleCounts":{"pb":3000}},"thresholdConfig":{"minSamples":60,"levels":[{"ceiling":10,"label":"极度低估"},{"ceiling":30,"label":"低估"},{"ceiling":70,"label":"合理"},{"ceiling":90,"label":"高估"},{"ceiling":100,"label":"极度高估"}]}}
""";
LatestMetricRank? Read(JsonNode node, double value = 1.45) => LatestMetricRank.Read(JsonSerializer.SerializeToElement(node), "2026-08-31", "pb", value);
var good = JsonNode.Parse(json)!;
if (Read(good) is not { Percentile: 31.2, State: "合理" }) throw new Exception("latest rank missing");
if (Read(good, 1.46) is not null) throw new Exception("mismatched value accepted");
int checks = 2;
foreach (var (field, replacement) in new[] { ("tradeDate", "2026-08-28"), ("calculationMode", "point_in_time"), ("percentilePeriod", "10y") })
{
    var altered = JsonNode.Parse(json)!;
    altered["latestResearch"]![field] = replacement;
    if (Read(altered) is not null) throw new Exception("mixed " + field);
    checks++;
}
foreach (var (group, number) in new[] { ("percentiles", -1.0), ("percentiles", 101.0), ("sampleCounts", 59.0) })
{
    var altered = JsonNode.Parse(json)!;
    altered["latestResearch"]![group]!["pb"] = number;
    if (Read(altered) is not null) throw new Exception("invalid " + group);
    checks++;
}
good["latestResearch"]!["percentiles"]!["pb"] = null;
if (Read(good) is not null) throw new Exception("missing rank became zero");
Console.WriteLine($"PASS {checks + 1} latest-metric rank checks");

const string derivedJson = """
{"peTtm":20,"earningsYield":5,"derivedFields":{"earnings_yield":{"parent":"pe_ttm","formula":"100 / pe_ttm","unit":"percent","independentEvidence":false}}}
""";
bool Valid(JsonNode node) => DerivedEarningsYield.IsValid(JsonSerializer.SerializeToElement(node));
if (!Valid(JsonNode.Parse(derivedJson)!)) throw new Exception("valid reciprocal hidden");
int derivedChecks = 1;
foreach (var (key, value) in new[] { ("peTtm", 0.0), ("peTtm", -2.0), ("earningsYield", .05), ("earningsYield", 0.0) })
{
    var changed = JsonNode.Parse(derivedJson)!;
    changed[key] = value;
    if (Valid(changed)) throw new Exception("invalid reciprocal accepted");
    derivedChecks++;
}
foreach (var key in new[] { "peTtm", "earningsYield", "derivedFields" })
{
    var changed = JsonNode.Parse(derivedJson)!;
    changed[key] = null;
    if (Valid(changed)) throw new Exception("missing reciprocal evidence accepted");
    derivedChecks++;
}
foreach (var key in new[] { "parent", "formula", "unit", "independentEvidence" })
{
    var changed = JsonNode.Parse(derivedJson)!;
    changed["derivedFields"]!["earnings_yield"]![key] = "wrong";
    if (Valid(changed)) throw new Exception("wrong reciprocal evidence accepted");
    derivedChecks++;
}
Console.WriteLine($"PASS {derivedChecks} earnings-yield presentation checks");

string? Notice(string payload, string day = "2026-08-31") =>
    LatestPublicationNotice.Read(JsonSerializer.Deserialize<JsonElement>(payload), day);
const string delayed = """
{"dataCompleteness":{"calendarStatus":"normal","pendingCurrentDates":["2026-09-01"]}}
""";
if (Notice(delayed) != "待更新 1 个交易日 · 当前显示 2026-08-31")
    throw new Exception("verified delayed date not shown");
int noticeChecks = 1;
const string duplicateDelayed = """
{"dataCompleteness":{"calendarStatus":"normal","pendingCurrentDates":["2026-09-01","2026-09-01","2026-09-02"]}}
""";
if (Notice(duplicateDelayed) != "待更新 2 个交易日 · 当前显示 2026-08-31")
    throw new Exception("pending trading dates not deduplicated");
noticeChecks++;
foreach (var payload in new[]
{
    "{\"dataCompleteness\":{\"calendarStatus\":\"normal\",\"pendingCurrentDates\":[]}}",
    "{\"dataCompleteness\":{\"calendarStatus\":\"unknown\",\"pendingCurrentDates\":[\"2026-09-01\"]}}",
    "{\"dataCompleteness\":{\"calendarStatus\":\"normal\",\"pendingCurrentDates\":[\"bad-date\"]}}",
    "{\"dataCompleteness\":{\"calendarStatus\":\"normal\",\"pendingCurrentDates\":[\"2026-08-31\"]}}"
})
{
    if (Notice(payload) is not null) throw new Exception("unverified or non-delayed date shown");
    noticeChecks++;
}
if (Notice(delayed, "bad-date") is not null) throw new Exception("invalid latest date accepted");
Console.WriteLine($"PASS {noticeChecks + 1} latest-publication notice checks");

string Completeness(string payload) =>
    LatestDataCompleteness.Read(JsonSerializer.Deserialize<JsonElement>(payload));
if (Completeness("{\"dataCompleteness\":{\"calendarStatus\":\"normal\",\"historicalMissingDates\":[],\"pendingCurrentDates\":[]}}")
    != "数据完整性 · 交易日完整") throw new Exception("complete calendar not recognized");
if (Completeness("{\"dataCompleteness\":{\"calendarStatus\":\"normal\",\"historicalMissingDates\":[\"2026-08-20\",\"2026-08-20\"],\"pendingCurrentDates\":[]}}")
    != "数据完整性 · 缺失 1 个交易日") throw new Exception("missing dates not deduplicated");
if (Completeness("{\"dataCompleteness\":{\"calendarStatus\":\"normal\",\"historicalMissingDates\":[],\"pendingCurrentDates\":[\"2026-09-01\"]}}")
    != "数据完整性 · 等待 1 个最新交易日") throw new Exception("pending latest date not shown");
if (Completeness("{\"dataCompleteness\":{\"calendarStatus\":\"normal\",\"missingDates\":[\"2026-09-01\"],\"historicalMissingDates\":[],\"pendingCurrentDates\":[\"2026-09-01\"]}}")
    != "数据完整性 · 等待 1 个最新交易日") throw new Exception("legacy combined missing dates promoted to historical gap");
foreach (var payload in new[]
{
    "{}",
    "{\"dataCompleteness\":{\"calendarStatus\":\"unknown\",\"historicalMissingDates\":[],\"pendingCurrentDates\":[]}}",
    "{\"dataCompleteness\":{\"calendarStatus\":\"normal\",\"historicalMissingDates\":null,\"pendingCurrentDates\":[]}}",
    "{\"dataCompleteness\":{\"calendarStatus\":\"normal\",\"historicalMissingDates\":[\"bad-date\"],\"pendingCurrentDates\":[]}}"
})
{
    if (!Completeness(payload).Contains("待核验")) throw new Exception("invalid completeness promoted");
}
Console.WriteLine("PASS 8 latest-data completeness checks");

string? Stamp(string payload) => LatestObservationTimestamp.Read(
    JsonSerializer.Deserialize<JsonElement>(payload),
    new DateTimeOffset(2026, 9, 1, 22, 0, 0, TimeSpan.FromHours(8)));
if (Stamp("{\"updatedAt\":\"2026-09-01T13:10:08Z\"}") != "更新时间 · 2026-09-01 21:10")
    throw new Exception("UTC update instant not shown in China time");
foreach (var payload in new[] { "{}", "{\"updatedAt\":null}", "{\"updatedAt\":\"bad\"}",
    "{\"updatedAt\":\"2026-09-02T00:00:00+08:00\"}" })
{
    if (Stamp(payload) is not null) throw new Exception("invalid or future update stamp shown");
}
Console.WriteLine("PASS 5 latest-observation timestamp checks");
