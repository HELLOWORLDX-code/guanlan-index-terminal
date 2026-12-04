using System.Text.Json;

namespace GuanlanDesktop.Controls;

/// <summary>Comparison requires at least one visible, valid valuation rank.</summary>
internal static class ChartComparisonAvailability
{
    internal static double? Rank(JsonElement row, string metric)
    {
        if (row.ValueKind != JsonValueKind.Object) return null;

        JsonElement value;
        if (metric == "composite")
        {
            if (!row.TryGetProperty("compositePercentile", out value)) return null;
        }
        else
        {
            if (!row.TryGetProperty("percentiles", out var ranks)
                || ranks.ValueKind != JsonValueKind.Object
                || !ranks.TryGetProperty(metric, out value)) return null;
        }

        return value.ValueKind == JsonValueKind.Number
            && value.TryGetDouble(out var rank)
            && double.IsFinite(rank)
            && rank is >= 0 and <= 100 ? rank : null;
    }

    internal static bool HasVisibleRank(IEnumerable<JsonElement> rows,
        IEnumerable<string> visibleMetrics)
    {
        var metrics = visibleMetrics.ToArray();
        return metrics.Length > 0 && rows.Any(row => metrics.Any(metric => Rank(row, metric).HasValue));
    }

    // Backend valuation state belongs to the requested metric, not to whichever
    // other overlay happens to have a rank on this trading day.
    internal static double? StateRank(JsonElement row, string sourceMetric,
        IReadOnlySet<string> hiddenMetrics)
        => sourceMetric == "close" || hiddenMetrics.Contains(sourceMetric)
            ? null : Rank(row, sourceMetric);

    // Composite is itself a percentile; there is no separate raw composite value.
    internal static string CompositeText(JsonElement row)
        => Rank(row, "composite") is { } rank ? $"{rank:F2}%" : "—";

    // Raw single-metric observations still have their own metric cell. Only
    // comparison without its selected state basis collapses to price-only.
    internal static bool PriceOnlySnapshot(string mode, string sourceMetric,
        bool valuationAvailable, bool valuation)
        => sourceMetric == "close" || (mode == "comparison" ? !valuation : !valuationAvailable);
}
