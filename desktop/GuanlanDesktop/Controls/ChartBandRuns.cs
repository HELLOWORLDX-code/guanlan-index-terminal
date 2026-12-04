using System.Text.Json;

namespace GuanlanDesktop.Controls;

internal readonly record struct ChartBandSample(int Index, double Q10, double Q30,
    double Q50, double Q70, double Q90);

internal static class ChartBandRuns
{
    internal static double? Value(JsonElement row, string key)
    {
        if (Read(0, row) is not { } sample) return null;
        return key switch { "q10" => sample.Q10, "q30" => sample.Q30,
            "q50" => sample.Q50, "q70" => sample.Q70, "q90" => sample.Q90, _ => null };
    }

    // Read each boundary once per day. A partial or crossed envelope is a gap,
    // never a zero boundary or an area spanning an unavailable observation.
    internal static ChartBandSample? Read(int index, JsonElement row)
    {
        if (row.ValueKind != JsonValueKind.Object ||
            !row.TryGetProperty("bands", out var bands) || bands.ValueKind != JsonValueKind.Object)
            return null;
        double? Get(string key) => bands.TryGetProperty(key, out var v) &&
            v.ValueKind == JsonValueKind.Number && v.TryGetDouble(out var d) &&
            double.IsFinite(d) && d > 0 ? d : null;
        if (Get("q10") is not { } a || Get("q30") is not { } b ||
            Get("q50") is not { } c || Get("q70") is not { } d || Get("q90") is not { } e ||
            a > b || b > c || c > d || d > e) return null;
        return new(index, a, b, c, d, e);
    }

    internal static IReadOnlyList<List<ChartBandSample>> Build(int first, int last,
        Func<int, ChartBandSample?> read, Func<int, bool> breakBefore)
    {
        var result = new List<List<ChartBandSample>>();
        List<ChartBandSample>? run = null;
        void Flush()
        {
            if (run is { Count: > 1 }) result.Add(run);
            run = null;
        }
        for (int i = first; i <= last; i++)
        {
            if (breakBefore(i)) Flush();
            if (read(i) is not { } sample) { Flush(); continue; }
            (run ??= new()).Add(sample);
        }
        Flush();
        return result;
    }
}
