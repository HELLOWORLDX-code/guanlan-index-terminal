using System.Text.Json;
using System.Text.Json.Nodes;
using GuanlanDesktop.Services;

if (args.SequenceEqual(new[] { "--real-pipes" }))
{
    await RealPipeTests.Run();
    return;
}

const string sample = """
{"indexCode":"000300.CSI","frequency":"daily","metric":"pb","chartMode":"valuation_band","percentilePeriod":"all","calculationMode":"current","startDate":"2026-08-03","endDate":"2026-08-04","items":[{"tradeDate":"2026-08-03","metricValue":1.2,"psTtm":null,"bands":{"q10":1000,"q30":2000,"q50":3000,"q70":4000,"q90":5000}},{"tradeDate":"2026-08-04","metricValue":1.3}]}
""";
int checks = 0;
if (ResearchChartResponse.ResolveCode("000300") != "000300.CSI"
    || ResearchChartResponse.ResolveCode("000016SH") != "000016.SH")
    throw new Exception("reviewed_ui_identity_resolution_failed");
checks++;
using (var shortCodeDoc = JsonDocument.Parse(sample))
{
    if (ResearchChartResponse.Read(shortCodeDoc.RootElement, "000300", "pb", "valuation_band", "all", "current", null, null).Length != 2)
        throw new Exception("short_code_response_rejected");
    checks++;
    try { ResearchChartResponse.Read(shortCodeDoc.RootElement, "000905", "pb", "valuation_band", "all", "current", null, null); throw new Exception("wrong_index_accepted"); }
    catch (IOException) { checks++; }
}
foreach (var prohibited in new[] { "930903", "930903.CSI", "000300SH", "unknown" })
{
    try { ResearchChartResponse.ResolveCode(prohibited); throw new Exception("invalid_route_accepted"); }
    catch (IOException) { checks++; }
}
var changedRoutes = File.ReadAllBytes(ResearchChartResponse.RoutesPath);
changedRoutes[^1] ^= 1;
try { ResearchChartResponse.ResolveCode("000300", changedRoutes); throw new Exception("tampered_route_accepted"); }
catch (IOException) { checks++; }
JsonElement[] Read(JsonElement root) => ResearchChartResponse.Read(root,"000300.CSI","pb","valuation_band","all","current",null,null);
void Reject(Action<JsonObject> change)
{
    var obj = JsonNode.Parse(sample)!.AsObject(); change(obj);
    using var doc = JsonDocument.Parse(obj.ToJsonString());
    try { Read(doc.RootElement); throw new Exception("accepted_invalid_response"); }
    catch (IOException) { checks++; }
}
JsonElement[] retained;
using (var doc = JsonDocument.Parse(sample)) retained = Read(doc.RootElement);
if (retained.Length != 2 || retained[0].GetProperty("psTtm").ValueKind != JsonValueKind.Null
    || retained[0].GetProperty("bands").GetProperty("q90").GetInt32() != 5000)
    throw new Exception("original_values_not_preserved");
checks++;
foreach (var key in new[]{"indexCode","frequency","metric","chartMode","percentilePeriod","calculationMode"})
    Reject(o => o[key] = "wrong");
Reject(o => o.Remove("indexCode"));
Reject(o => o["startDate"] = "invalid");
Reject(o => o["endDate"] = "2026-08-01");
Reject(o => o["items"] = new JsonObject());
Reject(o => o["items"]![1]!["tradeDate"] = "2026-08-03");
Reject(o => o["items"]![0]!["tradeDate"] = "2026-08-02");
Reject(o => o["items"]![1] = null);
// Cancellation must stop validation even for an otherwise valid response.
using (var cancelled = new CancellationTokenSource())
using (var doc = JsonDocument.Parse(sample))
{
    cancelled.Cancel();
    try
    {
        ResearchChartResponse.Read(doc.RootElement,"000300.CSI","pb","valuation_band",
            "all","current",null,null,cancelled.Token);
        throw new Exception("cancelled_response_accepted");
    }
    catch (OperationCanceledException) { checks++; }
}
// Background preparation must return detached JSON usable after document disposal.
var detached = await Task.Run(() =>
{
    using var doc = JsonDocument.Parse(sample);
    return (Root: doc.RootElement.Clone(), Rows: Read(doc.RootElement));
});
if (detached.Root.GetProperty("items").GetArrayLength() != detached.Rows.Length
    || detached.Rows[0].GetProperty("metricValue").GetDouble() != 1.2)
    throw new Exception("background_payload_lifetime_invalid");
checks++;
// Optional actual payloads are read from stdin. No data is persisted/exported.
if (args.Contains("--stdin"))
{
    using var doc = JsonDocument.Parse(Console.In.ReadToEnd());
    foreach (var response in doc.RootElement.EnumerateArray())
    {
        string T(string key) => response.GetProperty(key).GetString()!;
        var rows = ResearchChartResponse.Read(response,T("indexCode"),T("metric"),T("chartMode"),
            T("percentilePeriod"),T("calculationMode"),T("startDate"),T("endDate"));
        if (rows.Length < 20) throw new Exception("real_days_below_twenty");
        var originals = response.GetProperty("items").EnumerateArray().ToArray();
        for (int i=0;i<rows.Length;i++)
            if (rows[i].GetRawText() != originals[i].GetRawText()) throw new Exception("native_row_mismatch");
        Console.WriteLine($"{T("indexCode")} {T("metric")} {rows.Length} original daily rows preserved");
    }
}
await OutputReaderTests.Run();
Console.WriteLine($"PASS {checks} native response checks");
