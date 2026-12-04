using GuanlanDesktop.Models;

namespace GuanlanDesktop.Services;

/// <summary>
/// Produces an index's own historical percentile for one metric. It never
/// combines different indices, definitions, source lineages, dates, or raw
/// database data. Ties use the mid-rank convention, preventing arbitrary
/// high/low classification when a metric repeats the same value.
/// </summary>
public static class HistoricalMetricPercentileCalculator
{
    public static HistoricalMetricPercentileResult TryCalculate(
        HistoricalMetricSeries series,
        int minimumSampleCount)
    {
        ArgumentNullException.ThrowIfNull(series);
        if (minimumSampleCount is < 1 or > 10_000
            || string.IsNullOrWhiteSpace(series.CanonicalId)
            || string.IsNullOrWhiteSpace(series.Metric)
            || string.IsNullOrWhiteSpace(series.DefinitionId)
            || !IsSha256(series.SourceLineageDigest)
            || series.Points is null
            || series.Points.Count < minimumSampleCount)
        {
            return Restricted("历史样本或指标口径不足");
        }

        var dates = new HashSet<DateOnly>();
        HistoricalMetricPoint? target = null;
        foreach (var point in series.Points)
        {
            if (!dates.Add(point.Date)
                || point.Date > series.TargetDate
                || !double.IsFinite(point.Value))
            {
                return Restricted("历史序列日期或数值无效");
            }

            if (point.Date == series.TargetDate)
            {
                target = point;
            }
        }

        if (target is null)
        {
            return Restricted("目标交易日缺少同口径指标");
        }

        var less = series.Points.Count(point => point.Value < target.Value);
        var equal = series.Points.Count(point => point.Value == target.Value);
        var percentile = Math.Round((less + (equal / 2d)) * 100d / series.Points.Count, 2, MidpointRounding.AwayFromZero);
        return new HistoricalMetricPercentileResult(true, percentile, series.Points.Count, string.Empty);
    }

    private static HistoricalMetricPercentileResult Restricted(string reason) =>
        new(false, null, 0, reason);

    private static bool IsSha256(string value) =>
        value.Length == 64 && value.All(character => character is >= '0' and <= '9' or >= 'a' and <= 'f' or >= 'A' and <= 'F');
}
