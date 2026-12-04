using System.Text.Json;
using System.Text.Json.Nodes;
using GuanlanDesktop.Models;
using GuanlanDesktop.Services;

static AutomaticAssessmentPlan Plan(string metric) => new("测试模型", "", "v1", [metric], 1600, "质量证据仍需核验", "", "", [], true, false, false, false)
{ AssessmentRouteId="fixture", EvaluationComponents=[new(metric, "valuation", "lower_is_cheaper", 10000)] };
static JsonElement Response(double? pe=20, double? rank=85, int count=2000, string day="2026-08-28") =>
    JsonSerializer.SerializeToElement(new { latestResearch=new { tradeDate=day, calculationMode="current", percentilePeriod="all",
        values=new Dictionary<string,double?> { ["pe_ttm"]=pe, ["pb"]=1.4 },
        percentiles=new Dictionary<string,double?> { ["pe_ttm"]=rank, ["pb"]=20 },
        sampleCounts=new Dictionary<string,int> { ["pe_ttm"]=count, ["pb"]=2000 } },
        thresholdConfig=new { levels=new[] { new { ceiling=30, label="低估" }, new { ceiling=70, label="合理" }, new { ceiling=100, label="高估" } } } });
int passed=0;
void Check(bool condition, string name) { if(!condition) throw new Exception(name); passed++; }
var today=new DateOnly(2026,8,30);
var r=ResearchMethodSummary.Build(Plan("PE"),Response(),today);
Check(r.Method.Contains("PE-TTM") && r.Verdict.Contains("高估") && r.Verdict.Contains("85.00%"), "primary PE, not PB");
Check(r.Verdict.Contains("2026-08-28") && !r.Verdict.Contains("今日"), "old value never today");
Check(r.Observations.Single() is { Band: "70%–100%", DistanceToNext: "已处最高估值档" }, "current band and terminal distance");
var middle = ResearchMethodSummary.Build(Plan("PE"), Response(rank:55), today).Observations.Single();
Check(middle.Band == "30%–70%" && middle.DistanceToNext == "距下一档 15.00 个百分点", "distance to next valuation band");
Check(ResearchMethodSummary.Build(Plan("DY"),Response(),today).Verdict.Contains("数据不足"), "no dividend fallback to PE");
Check(ResearchMethodSummary.Build(Plan("PE"),Response(pe:-2),today).Verdict.Contains("数据不足"), "negative PE");
Check(ResearchMethodSummary.Build(Plan("PE"),Response(count:60),today).Verdict.Contains("数据不足"), "model history floor");
Check(ResearchMethodSummary.Build(Plan("PE"),Response(day:"2026-08-31"),today).Verdict.Contains("暂不能"), "future date");
Check(ResearchMethodSummary.Build(null,Response(),today).Verdict.Contains("暂不能"), "no generic model");
Check(ResearchMethodSummary.Build(Plan("PB"),Response(),today).Verdict.Contains("低估"), "PB independent rank");
Check(ResearchMethodSummary.Build(Plan("PE"),Response(rank:null),today).Verdict.Contains("数据不足"), "missing rank");
foreach (var (key, replacement) in new (string, JsonNode?)[] {
    ("calculationMode", JsonValue.Create("point_in_time")), ("calculationMode", null),
    ("calculationMode", JsonValue.Create(1)), ("percentilePeriod", JsonValue.Create("10y")),
    ("percentilePeriod", null), ("percentilePeriod", new JsonArray()) })
{
    var node = JsonNode.Parse(Response().GetRawText())!;
    node["latestResearch"]![key] = replacement;
    var mixed = ResearchMethodSummary.Build(Plan("PE"), JsonSerializer.SerializeToElement(node), today);
    Check(mixed.Observations.Count == 0 && mixed.Verdict.Contains("口径"), "mixed method scope rejected " + key);
}
foreach (var invalid in new[] { "null", "[]", "{}", "{\"latestResearch\":{\"tradeDate\":42}}" })
    Check(ResearchMethodSummary.Build(Plan("PE"), JsonDocument.Parse(invalid).RootElement, today).Observations.Count == 0,
        "invalid envelope has no conclusion");
foreach (var config in new[] { "null", "[]", "{}", "{\"levels\":null}", "{\"levels\":[]}",
    "{\"levels\":[{\"ceiling\":100,\"label\":\"合理\"},{\"ceiling\":30,\"label\":\"低估\"}]}",
    "{\"levels\":[{\"ceiling\":70,\"label\":\"合理\"}]}",
    "{\"levels\":[{\"ceiling\":30,\"label\":\"低估\"},{\"ceiling\":100,\"label\":\"低估\"}]}",
    "{\"levels\":[{\"ceiling\":100,\"label\":\" \"}]}",
    "{\"levels\":[{\"ceiling\":\"100\",\"label\":\"合理\"}]}" })
{
    var node = JsonNode.Parse(Response(rank:20).GetRawText())!;
    node["thresholdConfig"] = JsonNode.Parse(config);
    Check(ResearchMethodSummary.Build(Plan("PE"), JsonSerializer.SerializeToElement(node), today).Observations.Count == 0,
        "malformed full threshold configuration rejected");
}
// A prior-day reference must carry the same independent current/all scope.
var fallback = JsonNode.Parse(Response(pe:null).GetRawText())!;
var prior = JsonNode.Parse(Response(day:"2026-08-27").GetRawText())!["latestResearch"]!.DeepClone();
fallback["latestMetricResearch"] = new JsonObject { ["pe_ttm"] = prior };
var accepted = ResearchMethodSummary.Build(Plan("PE"), JsonSerializer.SerializeToElement(fallback), today);
Check(accepted.Observations.Count == 1 && accepted.DateLabel.Contains("2026-08-27"), "dated reference remains separate");
prior["calculationMode"] = 1;
Check(ResearchMethodSummary.Build(Plan("PE"), JsonSerializer.SerializeToElement(fallback), today).Observations.Count == 0,
    "wrong reference scope type safely rejected");
Console.WriteLine($"PASS {passed} method/readout checks");
