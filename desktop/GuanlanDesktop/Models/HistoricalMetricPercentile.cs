namespace GuanlanDesktop.Models;

/// <summary>
/// One same-definition historical observation for a single index metric. The
/// metric's definition and source lineage are carried by the enclosing series;
/// no raw source response or provider text enters the calculation layer.
/// </summary>
public sealed record HistoricalMetricPoint(DateOnly Date, double Value);

/// <summary>
/// A bounded, per-index series supplied only after its metric definition,
/// source lineage and PR/TR applicability were independently verified.
/// </summary>
public sealed record HistoricalMetricSeries(
    string CanonicalId,
    string Metric,
    string DefinitionId,
    string SourceLineageDigest,
    DateOnly TargetDate,
    IReadOnlyList<HistoricalMetricPoint> Points);

/// <summary>
/// Result of a historical percentile attempt. A failed calculation carries no
/// percentile so callers cannot convert an invalid series into a score.
/// </summary>
public sealed record HistoricalMetricPercentileResult(
    bool IsCalculated,
    double? Percentile,
    int SampleCount,
    string RestrictedReason);
