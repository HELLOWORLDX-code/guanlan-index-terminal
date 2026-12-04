using GuanlanDesktop.Controls;
using System.Text.Json;

if (args.SequenceEqual(new[] { "--stdin-bands" }))
{
    using var input = JsonDocument.Parse(Console.In.ReadToEnd());
    var response = input.RootElement;
    string Value(string key) => response.GetProperty(key).GetString()!;
    var rows = GuanlanDesktop.Services.ResearchChartResponse.Read(response, Value("indexCode"),
        Value("metric"), Value("chartMode"), Value("percentilePeriod"), Value("calculationMode"),
        Value("startDate"), Value("endDate"));
    var gaps = ChartCalendarBreaks.Build(response, rows);
    var runs = ChartBandRuns.Build(0, rows.Length-1, i=>ChartBandRuns.Read(i,rows[i]), gaps.Contains);
    Console.WriteLine(JsonSerializer.Serialize(new {
        dates=rows.Select(r=>r.GetProperty("tradeDate").GetString()),
        boundaries=rows.Select(r=>new[]{"q10","q30","q50","q70","q90"}.Select(k=>ChartBandRuns.Value(r,k))),
        runs=runs.Select(r=>r.Select(d=>d.Index)), breaks=gaps.Order()
    }));
    return;
}

int checks = 0;
BandRunTests.Run();
void Verify(string[] levels, bool[] valid, int first, int last)
{
    var expected = new List<(int, int, string)>();
    for (int i=first+1;i<=last;i++)
        if(valid[i-1] && valid[i]) expected.Add((i-1,i,levels[i]));
    var runs = ChartStateRuns.Build(first,last,i=>valid[i],i=>levels[i]);
    var actual = runs.SelectMany(r=>Enumerable.Range(r.Start+1,r.End-r.Start)
        .Select(i=>(i-1,i,r.Level))).ToArray();
    if(!expected.SequenceEqual(actual)) throw new Exception("daily_edges_or_states_changed");
    checks++;
}
Verify(["a","b","b","c"],[true,true,true,true],0,3);
Verify(["a","a","a","a","a"],[true,true,false,true,true],0,4);
Verify(["a","a","a"],[false,true,false],0,2);
Verify(["a"],[true],0,0);
Verify(["a","b","c","a"],[true,true,true,true],1,2);
// Exhaustive states and gaps: comparison against the former per-edge algorithm.
for(int states=0;states<64;states++)
for(int gaps=0;gaps<64;gaps++)
{
    var labels=Enumerable.Range(0,6).Select(i=>(states & (1<<i))==0 ? "low":"high").ToArray();
    var present=Enumerable.Range(0,6).Select(i=>(gaps & (1<<i))==0).ToArray();
    Verify(labels,present,0,5);
}
var longRun=ChartStateRuns.Build(0,9999,_=>true,_=>"fair");
if(longRun.Count!=1 || longRun[0].Start!=0 || longRun[0].End!=9999)
    throw new Exception("uniform_run_not_coalesced");
checks++;
if(args.Contains("--stdin"))
{
    using var doc=JsonDocument.Parse(Console.In.ReadToEnd());
    var items=doc.RootElement.GetProperty("items").EnumerateArray().ToArray();
    var levels=items.Select(r=>r.GetProperty("valuationLevel").ValueKind==JsonValueKind.String
        ? r.GetProperty("valuationLevel").GetString()! : "—").ToArray();
    var valid=items.Select(r=>r.GetProperty("closePrice").ValueKind==JsonValueKind.Number
        && r.GetProperty("closePrice").TryGetDouble(out var v) && double.IsFinite(v)).ToArray();
    Verify(levels,valid,0,items.Length-1);
    var runs=ChartStateRuns.Build(0,items.Length-1,i=>valid[i],i=>levels[i]);
    int edges=Enumerable.Range(1,Math.Max(0,items.Length-1)).Count(i=>valid[i-1]&&valid[i]);
    Console.WriteLine($"Actual daily rows {items.Length}; previous line controls {edges}; new polylines {runs.Count}; every edge/state unchanged");
}
Console.WriteLine($"PASS {checks} state geometry checks; 9,999 same-state edges become 1 polyline with 10,000 original points");
