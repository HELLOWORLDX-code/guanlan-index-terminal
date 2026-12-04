using System.Text.Json;

namespace GuanlanDesktop.Services;

public sealed record LatestMetricRank(double Percentile, string State)
{
    public static LatestMetricRank? Read(JsonElement response, string day, string key, double value)
    {
        if (!response.TryGetProperty("latestResearch", out var research) || research.ValueKind != JsonValueKind.Object
            || String(research, "tradeDate") != day || String(research, "calculationMode") != "current"
            || String(research, "percentilePeriod") != "all"
            || Number(research, "values", key) != value
            || !response.TryGetProperty("thresholdConfig", out var config)
            || !config.TryGetProperty("minSamples", out var floor) || !floor.TryGetInt32(out int minSamples) || minSamples < 1
            || Number(research, "sampleCounts", key) is not double count || count < minSamples
            || Number(research, "percentiles", key) is not double rank || rank < 0 || rank > 100
            || !config.TryGetProperty("levels", out var levels) || levels.ValueKind != JsonValueKind.Array) return null;
        foreach (var level in levels.EnumerateArray())
            if (level.TryGetProperty("ceiling", out var ceiling) && ceiling.TryGetDouble(out double limit)
                && limit >= rank && String(level, "label") is string label && label.Length > 0)
                return new(rank, label);
        return null;
    }

    private static string? String(JsonElement e, string key) => e.TryGetProperty(key, out var p) && p.ValueKind == JsonValueKind.String ? p.GetString() : null;
    private static double? Number(JsonElement e, string group, string key) =>
        e.TryGetProperty(group, out var g) && g.ValueKind == JsonValueKind.Object && g.TryGetProperty(key, out var p)
        && p.ValueKind == JsonValueKind.Number && p.TryGetDouble(out double n) && double.IsFinite(n) ? n : null;
}
