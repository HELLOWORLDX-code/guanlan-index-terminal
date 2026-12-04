using System.Collections.ObjectModel;
using System.Text.Json;
using GuanlanDesktop.Controls;

namespace GuanlanDesktop.Services;

internal enum ResearchCapabilityState { Unknown, Available, Unavailable }
internal sealed record ResearchCapability(ResearchCapabilityState State, int Days = 0,
    string? FirstDate = null, string? LastDate = null, string? UnsupportedReason = null)
{
    internal static readonly ResearchCapability Unknown = new(ResearchCapabilityState.Unknown);
    internal static readonly ResearchCapability Unavailable = new(ResearchCapabilityState.Unavailable);
    internal string Notice => UnsupportedReason ?? (State switch
    {
        ResearchCapabilityState.Available => $"本次查询 {Days:N0} 天有日频记录 · {FirstDate} — {LastDate}",
        ResearchCapabilityState.Unavailable => "本次查询暂无可用日频数据",
        _ => "尚未确认；可选择后查询"
    });
}
internal sealed record ResearchCapabilityScope(string Code, string? Start, string? End,
    string Metric, string Mode, string Period, string Perspective, bool IncludeBands);
internal sealed record ResearchMetricCapability(ResearchCapability Raw, ResearchCapability Percentile,
    ResearchCapability Band);

/// <summary>Evidence about this response's dated rows, never source permission or model admission.</summary>
internal sealed class ResearchMetricCapabilities
{
    internal static readonly (string Key, string Field)[] Metrics =
    [("close", "closePrice"), ("pe_source", "peSource"), ("pe_ttm", "peTtm"), ("pe_lyr", "peLyr"),
     ("pb", "pb"), ("ps_ttm", "psTtm"), ("dividend_yield", "dividendYield"), ("composite", "compositePercentile")];
    internal ResearchCapabilityScope Scope { get; }
    private readonly IReadOnlyDictionary<string, ResearchMetricCapability> metrics;
    internal ResearchCapability Comparison { get; }
    internal ResearchCapability PriceState { get; }
    internal ResearchMetricCapability this[string metric] => metrics[metric];
    internal static bool SupportsBand(string metric) => metric is "pe_source" or "pe_ttm" or "pe_lyr" or "pb" or "ps_ttm";

    private ResearchMetricCapabilities(ResearchCapabilityScope scope,
        Dictionary<string, ResearchMetricCapability> values, ResearchCapability comparison, ResearchCapability priceState)
    { Scope = scope; metrics = new ReadOnlyDictionary<string, ResearchMetricCapability>(values); Comparison = comparison; PriceState = priceState; }

    internal static ResearchMetricCapabilities Build(ResearchCapabilityScope scope, IReadOnlyList<JsonElement> rows)
    {
        ResearchCapability Count(Func<JsonElement, bool> valid)
        {
            var days = rows.Where(valid).Select(row => row.GetProperty("tradeDate").GetString()!).ToArray();
            return days.Length == 0 ? ResearchCapability.Unavailable
                : new(ResearchCapabilityState.Available, days.Length, days[0], days[^1]);
        }
        var values = new Dictionary<string, ResearchMetricCapability>(StringComparer.Ordinal);
        foreach (var (key, field) in Metrics)
        {
            var rank = key == "close" ? new ResearchCapability(ResearchCapabilityState.Unavailable, UnsupportedReason: "点位不是估值分位")
                : Count(row => ChartComparisonAvailability.Rank(row, key) is not null);
            var raw = key == "composite" ? rank : Count(row =>
                ResearchChartValues.Number(row, field) is not null || key == scope.Metric
                    && (ResearchChartValues.Number(row, "metricValue") is not null
                        || ResearchChartValues.Number(row, "metricRawValue") is not null));
            // Non-selected null fields cannot disprove a negative original value:
            // the compact DTO supplies metricRawValue only for the selected metric.
            if (raw.State == ResearchCapabilityState.Unavailable && key != scope.Metric && key != "close" && key != "composite")
                raw = ResearchCapability.Unknown;
            var band = !SupportsBand(key) ? new ResearchCapability(ResearchCapabilityState.Unavailable, UnsupportedReason: "不支持折算点位估值带")
                : key != scope.Metric || !scope.IncludeBands ? ResearchCapability.Unknown
                : Count(row => ResearchChartValues.Number(row, "closePrice") is > 0
                    && ResearchChartValues.Number(row, "metricValue") is > 0 && ChartBandRuns.Read(0, row) is not null);
            values[key] = new(raw, rank, band);
        }
        return new(scope, values,
            Count(row => Metrics.Any(m => m.Key != "close" && ChartComparisonAvailability.Rank(row, m.Key) is not null)),
            Count(row => ResearchChartValues.Number(row, "closePrice") is > 0 && ChartComparisonAvailability.Rank(row, "composite") is not null));
    }

    internal ResearchCapability Mode(string mode) => mode switch
    {
        "raw" => this[Scope.Metric].Raw,
        "percentile" => this[Scope.Metric].Percentile,
        "valuation_band" => this[Scope.Metric].Band,
        "comparison" => Comparison,
        "price_state" => PriceState,
        _ => ResearchCapability.Unknown
    };
}

/// <summary>Fail closed at the one response publication boundary; never rewrite financial rows.</summary>
internal static class ResearchChartValues
{
    internal static double? Number(JsonElement row, string key) => row.ValueKind == JsonValueKind.Object
        && row.TryGetProperty(key, out var value) && value.ValueKind == JsonValueKind.Number
        && value.TryGetDouble(out var number) && double.IsFinite(number) ? number : null;
    private static bool Present(JsonElement row, string key) => row.TryGetProperty(key, out var value)
        && value.ValueKind != JsonValueKind.Null;
    private static string? Text(JsonElement row, string key) => row.TryGetProperty(key, out var value)
        && value.ValueKind == JsonValueKind.String ? value.GetString() : null;
    private static void Rank(JsonElement value)
    {
        if (value.ValueKind == JsonValueKind.Null) return;
        if (value.ValueKind != JsonValueKind.Number || !value.TryGetDouble(out var rank)
            || !double.IsFinite(rank) || rank < 0 || rank > 100) throw new IOException("chart_rank_invalid");
    }
    private static void Walk(JsonElement value, CancellationToken cancellation)
    {
        cancellation.ThrowIfCancellationRequested();
        if (value.ValueKind == JsonValueKind.Array)
            foreach (var item in value.EnumerateArray()) Walk(item, cancellation);
        else if (value.ValueKind == JsonValueKind.Object)
            foreach (var property in value.EnumerateObject())
            {
                if (property.Name == "percentile" || property.Name.EndsWith("Percentile", StringComparison.Ordinal)) Rank(property.Value);
                else if (property.Name == "percentiles" && property.Value.ValueKind != JsonValueKind.Null)
                {
                    if (property.Value.ValueKind != JsonValueKind.Object) throw new IOException("chart_ranks_invalid");
                    foreach (var rank in property.Value.EnumerateObject()) Rank(rank.Value);
                }
                Walk(property.Value, cancellation);
            }
    }
    internal static void Validate(JsonElement response, IReadOnlyList<JsonElement> rows, string metric, string mode,
        CancellationToken cancellation)
    {
        Walk(response, cancellation); // Includes latest/segments/summary aliases, not just plotted items.
        foreach (var row in rows)
        {
            cancellation.ThrowIfCancellationRequested();
            // One financial value has several presentation aliases. All
            // consumers must observe the same value, including nulls.
            if (metric != "close" && Number(row, "percentile") != ChartComparisonAvailability.Rank(row, metric))
                throw new IOException("chart_selected_rank_mismatch");
            foreach (var (key, alias) in new[] { ("pe_source", "peSourcePercentile"), ("pe_ttm", "pePercentile"),
                    ("pe_lyr", "peLyrPercentile"), ("pb", "pbPercentile"), ("ps_ttm", "psPercentile"),
                    ("dividend_yield", "dividendYieldExpensivePercentile"), ("earnings_yield", "earningsYieldExpensivePercentile") })
                    if (row.TryGetProperty(alias, out _) && Number(row, alias) != ChartComparisonAvailability.Rank(row, key))
                        throw new IOException("chart_metric_rank_alias_mismatch");
            if (metric == "composite")
            {
                if (row.TryGetProperty("metricValue", out var value)) Rank(value);
                if (Number(row, "metricValue") != Number(row, "compositePercentile")) throw new IOException("chart_composite_mismatch");
            }
            var selectedRank = Number(row, "percentile");
            if (metric == "close" && selectedRank is not null) throw new IOException("chart_price_is_not_rank");
            var stateRank = Number(row, "statePercentile");
            if (Present(row, "statePercentile") && stateRank != (mode == "price_state" ? Number(row, "compositePercentile") : selectedRank))
                throw new IOException("chart_state_basis_mismatch");
            if (stateRank is null && (Present(row, "valuationLevel") || Present(row, "valuationDetailLevel")))
                throw new IOException("chart_state_without_rank");
            foreach (var (key, field) in ResearchMetricCapabilities.Metrics.Where(m => m.Key is "pe_source" or "pe_ttm" or "pe_lyr"))
            {
                bool nonpositive = Number(row, field) is <= 0 || key == metric
                    && (Number(row, "metricRawValue") is <= 0 || Number(row, "metricValue") is <= 0);
                if (!nonpositive) continue;
                var alias = key switch { "pe_source" => "peSourcePercentile", "pe_ttm" => "pePercentile", _ => "peLyrPercentile" };
                if (ChartComparisonAvailability.Rank(row, key) is not null || Number(row, alias) is not null || key == metric && selectedRank is not null)
                    throw new IOException("chart_nonpositive_pe_rank");
                if (key == metric && row.TryGetProperty("bands", out var bands) && bands.ValueKind == JsonValueKind.Object
                    && bands.EnumerateObject().Any(p => p.Value.ValueKind != JsonValueKind.Null))
                    throw new IOException("chart_nonpositive_pe_band");
            }
            // A daily rank must be backed by that same day's named observation.
            // Do not borrow selected-metric aliases, neighbouring dates, or a
            // latestResearch snapshot (which has a different response shape).
            foreach (var (key, field) in ResearchMetricCapabilities.Metrics)
            {
                if (key is "close" or "composite" || ChartComparisonAvailability.Rank(row, key) is null) continue;
                var observation = Number(row, field);
                if (observation is null || (key == "dividend_yield" ? observation < 0 : observation <= 0))
                    throw new IOException("chart_metric_rank_without_observation");
            }
        }
        var dateIndex = rows.Select((row, index) => (Date: Text(row, "tradeDate")!, Index: index))
            .ToDictionary(item => item.Date, item => item.Index, StringComparer.Ordinal);
        int previousEnd = -1;
        if (response.TryGetProperty("valuationSegments", out var segments) && segments.ValueKind == JsonValueKind.Array)
            foreach (var segment in segments.EnumerateArray())
            {
                var start = Text(segment, "startDate"); var end = Text(segment, "endDate");
                if (start is null || end is null || !dateIndex.TryGetValue(start, out int a) || !dateIndex.TryGetValue(end, out int b)
                    || a <= previousEnd || b < a)
                    throw new IOException("chart_segment_basis_invalid");
                for (int i = a; i <= b; i++)
                    if (Number(rows[i], "statePercentile") is null || Text(rows[i], "valuationLevel") != Text(segment, "level"))
                        throw new IOException("chart_segment_basis_invalid");
                previousEnd = b;
            }
    }
}
