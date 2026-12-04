using System.Globalization;
using System.Text.Json;
using System.Text.Json.Nodes;
using Microsoft.VisualBasic.FileIO;
using GuanlanDesktop.Controls;
using GuanlanDesktop.Services;

// Read-only integration harness: exercise the same reader/exporter as the desktop.
// CSV stays in pipes; no research files or database rows are written.
if (args.SequenceEqual(new[] { "--stdin-csv" }))
{
    using var input = JsonDocument.Parse(Console.In.ReadToEnd());
    var request = input.RootElement;
    var data = request.GetProperty("response");
    string Value(string key) => data.GetProperty(key).GetString()!;
    var original = ResearchChartResponse.Read(data, Value("indexCode"), Value("metric"),
        Value("chartMode"), Value("percentilePeriod"), Value("calculationMode"),
        Value("startDate"), Value("endDate"));
    int left = request.GetProperty("left").GetInt32(), right = request.GetProperty("right").GetInt32();
    if (left < 0 || right < left || right >= original.Length) throw new InvalidDataException("Invalid viewport");
    Console.OutputEncoding = new System.Text.UTF8Encoding(false);
    DailyChartExport.WriteCsv(Console.Out, data, original[left..(right + 1)]);
    return;
}

int passed = 0;
void Check(bool good, string name) { if (!good) throw new Exception(name); Console.WriteLine("PASS " + name); passed++; }
JsonElement Parse(string json) { using var doc = JsonDocument.Parse(json); return doc.RootElement.Clone(); }
var response = Parse("""
{"frequency":"daily","indexCode":"000300.CSI","indexName":"测试指数","metric":"pe_ttm","chartMode":"valuation_band",
"percentilePeriod":"10y","calculationMode":"point_in_time","startDate":"2024-01-01","endDate":"2024-12-31",
"sampleScope":"rolling_as_of_date","referenceStartDate":null,
"configDigest":"fixture","calculatedAt":"2024-12-31T12:00:00Z","thresholdConfig":{"minSamples":60},"modelWeights":{"pe_ttm":0.4},"dataCompleteness":{"calendarStatus":"unknown"}}
""");
var first = Parse("""
{"tradeDate":"2024-01-02","closePrice":1234.5678912345,"peTtm":null,"peLyr":null,"pb":1.23,"psTtm":null,"dividendYield":0,
"metricValue":null,"metricRawValue":-12.5,"percentile":null,"compositePercentile":42.5,"stateMetric":"composite","statePercentile":42.5,
"peSourcePercentile":null,"pePercentile":null,"peLyrPercentile":null,"pbPercentile":42.5,"psPercentile":null,
"dividendYieldExpensivePercentile":70,"earningsYieldExpensivePercentile":null,
"valuationLevel":"合理","valuationDetailLevel":"合理偏低","dataSource":"test,\"quoted\"\nline","dataStatus":"pending","sourceDate":"2024-01-02",
"missingReason":{"pe_ttm":"negative"},"sampleCounts":{"pe_ttm":0,"pb":60},"effectiveWeights":{"pb":1},"weightCoverage":0.35,
"percentiles":{"pe_ttm":null,"pb":42.5,"ps_ttm":null,"pe_lyr":null,"dividend_yield":70},"bands":{"q10":100,"q30":200,"q50":300,"q70":400,"q90":500}}
""");
var node = JsonNode.Parse(first.GetRawText())!; node["tradeDate"] = "2024-01-03";
var second = Parse(node.ToJsonString());
var rows = new[] { first, second };
JsonElement WithRows(JsonElement context, params JsonElement[] source)
{
    var body = JsonNode.Parse(context.GetRawText())!;
    body["items"] = new JsonArray(source.Select(r => JsonNode.Parse(r.GetRawText())).ToArray());
    return Parse(body.ToJsonString());
}
response = WithRows(response, rows);
CultureInfo.CurrentCulture = CultureInfo.GetCultureInfo("de-DE");
using var output = new StringWriter(); DailyChartExport.WriteCsv(output, response, rows);
using var parser = new TextFieldParser(new StringReader(output.ToString())) { HasFieldsEnclosedInQuotes = true };
parser.SetDelimiters(","); var header = parser.ReadFields()!; var a = parser.ReadFields()!; var b = parser.ReadFields()!;
string Get(string key) => a[Array.IndexOf(header,key)];
Check(header.Length == 56 && a.Length == 56 && b.Length == 56, "56 columns aligned");
Check(parser.EndOfData, "exact daily row count without interpolation");
Check(Get("closePrice") == "1234.5678912345", "numeric precision independent of locale");
Check(Get("peTtm") == "" && Get("percentile") == "", "missing metric and percentile remain empty");
Check(Get("dividendYield") == "0", "valid zero yield retained");
Check(Get("metricRawValue") == "-12.5", "negative raw numeric value retained");
Check(Get("dataSource") == "test,\"quoted\"\nline", "quoted comma and newline roundtrip");
Check(Get("calculationMode") == "point_in_time" && Get("percentilePeriod") == "10y", "calculation context retained");
Check(Get("sampleScope") == "rolling_as_of_date" && Get("referenceStartDate") == "", "sample scope retained without inventing PIT reference start");
Check(Get("indexCode") == "000300.CSI", "canonical identity retained");
Check(Get("pb_expensivePercentile") == "42.5" && Get("dividend_yield_expensivePercentile") == "70", "per-metric expensiveness values retained without re-reversing yield");
Check(Get("pbPercentile") == "42.5" && Get("dividendYieldExpensivePercentile") == "70", "standardized daily percentile columns retained");
Check(Get("band_q10") == "100" && Get("band_q90") == "500", "dynamic band values retained");
Check(Get("sampleCounts").Contains("60") && Get("missingReason").Contains("negative"), "sample counts and missing reasons retained");
Check(DailyChartExport.Cell(Parse("\"=1+1\"")) == "\"'=1+1\"", "formula text neutralized");
Check(DailyChartExport.Cell(Parse("\"  @SUM(A1)\"")) == "\"'  @SUM(A1)\"", "whitespace-prefixed formula neutralized");
using var metadata = JsonDocument.Parse(DailyChartExport.Metadata(response, rows)); var m = metadata.RootElement;
Check(m.GetProperty("rowCount").GetInt32() == 2 && m.GetProperty("sampling").GetString() == "none", "metadata row count and no sampling");
Check(m.GetProperty("startDate").GetString() == "2024-01-01" && m.GetProperty("exportStartDate").GetString() == "2024-01-02", "query and export ranges distinct");
Check(m.GetProperty("thresholdConfig").GetProperty("minSamples").GetInt32() == 60, "threshold config retained");
Check(m.GetProperty("modelWeights").GetProperty("pe_ttm").GetDouble() == .4, "model weights retained");
Check(m.GetProperty("dataCompleteness").GetProperty("calendarStatus").GetString() == "unknown", "unknown completeness not promoted");
foreach (var invalid in new[] { Array.Empty<JsonElement>(), new[] { first, first }, new[] { second, first } })
{
    try { DailyChartExport.Validate(response, invalid); throw new Exception("Accepted invalid rows"); }
    catch (InvalidDataException) { Check(true, "invalid empty/duplicate/unsorted rows rejected"); }
}
node["tradeDate"] = "2024-01-05";
var third = Parse(node.ToJsonString());
var full = WithRows(response, first, second, third);
DailyChartExport.Validate(full, [second, third]);
Check(true, "complete viewport slice accepted despite calendar gap");
DailyChartExport.Validate(full, [second]);
Check(true, "single day viewport accepted");
void Reject(JsonElement context, JsonElement[] selected, string name)
{
    using var buffer = new StringWriter();
    try { DailyChartExport.WriteCsv(buffer, context, selected); throw new Exception("Accepted " + name); }
    catch (InvalidDataException) { Check(buffer.ToString() == "", name + " rejected before CSV header"); }
    try { DailyChartExport.Metadata(context, selected); throw new Exception("Accepted metadata " + name); }
    catch (InvalidDataException) { Check(true, name + " rejected for image/data metadata"); }
}
Reject(full, [first, third], "sampled middle day omission");
node["closePrice"] = 999;
Reject(full, [first, second, Parse(node.ToJsonString())], "altered raw value");
Reject(WithRows(response, first, third), rows, "invented day");
Reject(WithRows(response, second, first, third), rows, "unsorted original");
Reject(WithRows(response, first, first, second), rows, "duplicate original");
var absent = JsonNode.Parse(response.GetRawText())!; absent.AsObject().Remove("items");
Reject(Parse(absent.ToJsonString()), rows, "missing original response");

// More than 5,000 observations may be visually simplified, but CSV must still
// contain every original daily row in the selected range.
var largeRows = new List<JsonElement>();
var day = new DateOnly(2000, 1, 3);
while (largeRows.Count < 6001)
{
    if (day.DayOfWeek is not DayOfWeek.Saturday and not DayOfWeek.Sunday)
    {
        var item = JsonNode.Parse(first.GetRawText())!;
        item["tradeDate"] = day.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture);
        item["closePrice"] = 1000 + largeRows.Count;
        item["dataSource"] = "large-history-fixture";
        largeRows.Add(Parse(item.ToJsonString()));
    }
    day = day.AddDays(1);
}
var largeContextNode = JsonNode.Parse(response.GetRawText())!;
largeContextNode["startDate"] = largeRows[0].GetProperty("tradeDate").GetString();
largeContextNode["endDate"] = largeRows[^1].GetProperty("tradeDate").GetString();
largeContextNode["items"] = new JsonArray(largeRows.Select(r => JsonNode.Parse(r.GetRawText())).ToArray());
var largeContext = Parse(largeContextNode.ToJsonString());
var timer = System.Diagnostics.Stopwatch.StartNew();
using var largeOutput = new StringWriter();
DailyChartExport.WriteCsv(largeOutput, largeContext, largeRows.ToArray());
timer.Stop();
int physicalLines = largeOutput.ToString().Count(c => c == '\n');
Check(physicalLines == 6002, "6001 original daily rows exported without visual sampling");
using var largeMetadata = JsonDocument.Parse(DailyChartExport.Metadata(largeContext, largeRows.ToArray()));
Check(largeMetadata.RootElement.GetProperty("rowCount").GetInt32() == 6001
    && largeMetadata.RootElement.GetProperty("sampling").GetString() == "none",
    "large export metadata proves complete daily rows");
var zoomedRows = largeRows.Skip(3000).Take(51).ToArray();
using var zoomedOutput = new StringWriter(); DailyChartExport.WriteCsv(zoomedOutput, largeContext, zoomedRows);
Check(zoomedOutput.ToString().Count(c => c == '\n') == 52,
    "zoomed interval restores every original daily row");
Console.WriteLine($"PASS large daily export 6001 rows in {timer.ElapsedMilliseconds} ms");
Console.WriteLine($"{passed} tests passed");
