using GuanlanDesktop.Controls;
using System.Text.Json;

internal static class BandRunTests
{
    internal static void Run()
    {
        int checks = 0;
        void Check(bool pass) { if (!pass) throw new Exception("band_envelope_geometry"); checks++; }
        ChartBandSample? Read(string json)
        {
            using var doc = JsonDocument.Parse(json);
            return ChartBandRuns.Read(7, doc.RootElement);
        }
        Check(Read("{\"bands\":{\"q10\":10,\"q30\":20,\"q50\":30,\"q70\":40,\"q90\":50}}") == new ChartBandSample(7,10,20,30,40,50));
        string[] keys = ["q10", "q30", "q50", "q70", "q90"];
        foreach (var key in keys)
        foreach (var invalid in new[] { "null", "0", "-1", "\"missing\"", "1e400" })
        {
            var body = string.Join(",", keys.Select(k => $"\"{k}\":{(k == key ? invalid : "10")}"));
            Check(Read("{\"bands\":{" + body + "}}") is null);
        }
        foreach (var key in keys)
            Check(Read("{\"bands\":{" + string.Join(",", keys.Where(k => k != key).Select(k => $"\"{k}\":10")) + "}}") is null);
        Check(Read("{\"bands\":{\"q10\":10,\"q30\":30,\"q50\":20,\"q70\":40,\"q90\":50}}") is null);
        Check(Read("{\"bands\":null}") is null);
        Check(Read("{}") is null);
        Check(Read("null") is null);
        Check(Read("{\"bands\":{\"q10\":10,\"q30\":10,\"q50\":10,\"q70\":10,\"q90\":10}}") is not null);
        using (var valid = JsonDocument.Parse("{\"bands\":{\"q10\":10,\"q30\":20,\"q50\":30,\"q70\":40,\"q90\":50}}"))
        {
            for (int k=0;k<keys.Length;k++) Check(ChartBandRuns.Value(valid.RootElement, keys[k]) == (k+1)*10);
            Check(ChartBandRuns.Value(valid.RootElement, "unknown") is null);
        }
        foreach (var bad in new[] {
            "{\"bands\":{\"q10\":10,\"q30\":20,\"q70\":40,\"q90\":50}}",
            "{\"bands\":{\"q10\":10,\"q30\":30,\"q50\":20,\"q70\":40,\"q90\":50}}",
            "{\"bands\":null}", "{}" })
        {
            using var doc = JsonDocument.Parse(bad);
            foreach (var key in keys) Check(ChartBandRuns.Value(doc.RootElement, key) is null);
        }
        int calls = 0;
        ChartBandSample? Day(int i) { calls++; return new(i, i+1, i+2, i+3, i+4, i+5); }
        var full = ChartBandRuns.Build(0,9999,Day,_=>false);
        Check(calls == 10000 && full.Count == 1 && full[0].Count == 10000);
        for (int i=0;i<10000;i++) Check(full[0][i] == new ChartBandSample(i,i+1,i+2,i+3,i+4,i+5));
        var split = ChartBandRuns.Build(0,9,i=>i==4?null:Day(i),i=>i==7);
        Check(split.Count==3);
        Check(split.Select(r=>string.Join(",",r.Select(d=>d.Index))).SequenceEqual(new[]{"0,1,2,3","5,6","7,8,9"}));
        Check(ChartBandRuns.Build(3,3,Day,_=>false).Count==0);
        Check(ChartBandRuns.Build(4,3,Day,_=>false).Count==0);
        Check(ChartBandRuns.Build(0,5,_=>null,_=>false).Count==0);
        var viewport=ChartBandRuns.Build(10,12,Day,_=>false);
        Check(viewport.Single().Select(d=>d.Index).SequenceEqual(new[]{10,11,12}));
        Console.WriteLine($"PASS {checks} band geometry checks; all 10,000 daily boundaries retained, read once each");
    }
}
