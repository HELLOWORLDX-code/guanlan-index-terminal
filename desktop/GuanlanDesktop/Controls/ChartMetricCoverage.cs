using System.Text.Json;
namespace GuanlanDesktop.Controls;

internal sealed record MetricCoverageRow(string Key, string Label, int Available, int Observed,
    string First, string Last)
{
    internal double? Percent => Observed > 0 ? 100d * Available / Observed : null;
}

/// <summary>Dated field coverage only; never represents PIT or model eligibility.</summary>
internal static class ChartMetricCoverage
{
    internal static IReadOnlyList<MetricCoverageRow> Read(JsonElement response)
    {
        if (!response.TryGetProperty("dataCompleteness", out var data)
            || !data.TryGetProperty("metricCoverage", out var coverage)) return [];
        var result = new List<MetricCoverageRow>();
        foreach (var (key, label) in new[] { ("pe_source", "PE（来源口径）"), ("pe_ttm", "PE-TTM"),
            ("pe_lyr", "静态 PE"), ("pb", "PB"), ("earnings_yield", "盈利收益率"),
            ("ps_ttm", "PS-TTM"), ("dividend_yield", "股息率") })
        {
            if (!coverage.TryGetProperty(key, out var item)) continue;
            if (!item.TryGetProperty("availableDays", out var a) || !a.TryGetInt32(out int available)
                || !item.TryGetProperty("observedPriceDays", out var o) || !o.TryGetInt32(out int observed)
                || available < 0 || observed < available) throw new InvalidDataException("invalid_metric_coverage");
            string Date(string field) => item.TryGetProperty(field, out var d) && d.ValueKind == JsonValueKind.String
                ? d.GetString()! : "";
            string first = Date("firstAvailableDate"), last = Date("latestAvailableDate");
            if (available > 0 && (!DateOnly.TryParseExact(first, "yyyy-MM-dd", out _) ||
                !DateOnly.TryParseExact(last, "yyyy-MM-dd", out _) || string.CompareOrdinal(first, last) > 0))
                throw new InvalidDataException("invalid_metric_coverage_dates");
            result.Add(new(key, label, available, observed, first, last));
        }
        return result;
    }
}
