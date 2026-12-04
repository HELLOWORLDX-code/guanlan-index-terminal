using System.Text.Json;
using GuanlanDesktop.Controls;

int passed = 0;
void Check(bool ok, string label) { if (!ok) throw new Exception(label); passed++; Console.WriteLine("PASS " + label); }
// Isolated fixture only; never loaded into the production research database.
string Describe(string statistics, string items = "[{\"valuationLevel\":null}]")
{
    using var doc = JsonDocument.Parse("{\"startDate\":\"2026-01-01\",\"endDate\":\"2026-02-01\",\"thresholdConfig\":{\"levels\":[{\"label\":\"便宜档\"}]},\"statistics\":" + statistics + ",\"items\":" + items + "}");
    return ChartRegimeStatistics.Describe(doc.RootElement);
}
var missing = Describe("{\"便宜档\":{\"tradingDays\":0,\"shareOfAllTradingDays\":0},\"missingTradingDays\":20,\"currentDuration\":0,\"lastLowDate\":null,\"lastHighDate\":null}");
Check(missing.Contains("便宜档   0 天   0.00%"), "configured label and actual zero count");
Check(missing.Contains("20 天（不归入五档）"), "missing dates separate");
Check(missing.Contains("持续时间不可判定"), "missing endpoint not zero duration");
Check(missing.Contains("最近低估阶段起点：—"), "null date not invented");
Check(missing.Contains("不随图表局部缩放改变"), "query scope explicit");
var empty = Describe("{\"便宜档\":{\"tradingDays\":0,\"shareOfAllTradingDays\":null},\"missingTradingDays\":0}", "[]");
Check(empty.Contains("0 天   —%"), "empty denominator not zero percent");
var known = Describe("{\"便宜档\":{\"tradingDays\":3,\"shareOfAllTradingDays\":30},\"currentDuration\":3,\"missingTradingDays\":7,\"lastLowDate\":\"2026-01-29\",\"lastHighDate\":null}", "[{\"valuationLevel\":\"便宜档\"}]");
Check(known.Contains("已持续：3 个已有行情日"), "known endpoint duration");
Check(known.Contains("30.00%") && known.Contains("2026-01-29"), "server share and entry date");
using var absent = JsonDocument.Parse("{}");
Check(ChartRegimeStatistics.Describe(absent.RootElement) == "阶段统计尚未返回", "absent statistics safe");
Console.WriteLine($"{passed} tests passed");

// Graphical presentation must preserve nulls and the backend denominator.
ChartRegimeStatistics.Presentation Read(string stats, string items = "[{\"valuationLevel\":\"低估\"}]")
{
    using var d = JsonDocument.Parse("{\"startDate\":\"2026-01-01\",\"endDate\":\"2026-02-01\",\"thresholdConfig\":{\"levels\":[{\"label\":\"低估\"},{\"label\":\"合理\"}]},\"statistics\":" + stats + ",\"items\":" + items + "}");
    return ChartRegimeStatistics.Read(d.RootElement);
}
var graphic = Read("{\"低估\":{\"tradingDays\":3,\"shareOfAllTradingDays\":30},\"合理\":{\"tradingDays\":0,\"shareOfAllTradingDays\":0},\"missingTradingDays\":7,\"currentDuration\":3,\"lastLowDate\":\"2026-01-29\"}");
Check(graphic.Levels.Count == 2 && graphic.Levels[0].Label == "低估", "graphics retain configured order and labels");
Check(graphic.Levels[0].Days == 3 && graphic.Levels[0].Share == 30, "graphics retain backend counts and denominator");
Check(graphic.Levels[1].Days == 0 && graphic.Levels[1].Share == 0, "real zero is distinguishable from missing");
Check(graphic.MissingDays == 7 && graphic.LastLow == "2026-01-29" && graphic.LastHigh == "—", "missing count and dates preserved");
Check(graphic.Duration == 3 && graphic.Start == "2026-01-01", "query duration and scope preserved");
var nulls = Read("{}", "[]");
Check(nulls.Levels.All(x => x.Share is null && x.Days is null) && nulls.Duration is null, "empty values do not become zero bars");
var bad = Read("{\"低估\":{\"tradingDays\":1.5,\"shareOfAllTradingDays\":101},\"合理\":{\"tradingDays\":-1,\"shareOfAllTradingDays\":-2}}");
Check(bad.Levels.All(x => x.Share is null && x.Days is null), "invalid shares and fractional days rejected");
var unknown = Read("{\"currentDuration\":5}", "[{\"valuationLevel\":null}]");
Check(unknown.Duration is null, "missing endpoint cannot claim current duration");
Check(!ChartRegimeStatistics.Read(absent.RootElement).Available, "missing response has no chart data");
Console.WriteLine($"{passed} total tests passed");
