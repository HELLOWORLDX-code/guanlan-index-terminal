namespace GuanlanDesktop.Models;

/// <summary>
/// Hash-verified historical PE/PB observations retained from the local cache.
/// These observations remain explicitly outside monitoring freshness and formal
/// valuation: they are shown only with their own date and retained-data state.
/// </summary>
public sealed record LocalRetainedMetricObservationSnapshotResult(
    LocalRetainedMetricObservationSnapshotState State,
    string StatusText,
    IReadOnlyDictionary<string, IReadOnlyList<LocalRetainedMetricObservation>> Entries)
{
    public bool IsVerified => State == LocalRetainedMetricObservationSnapshotState.Verified;

    public static LocalRetainedMetricObservationSnapshotResult Unavailable() => new(
        LocalRetainedMetricObservationSnapshotState.Unavailable,
        "历史基础指标尚未生成；不展示未校验数值。",
        new Dictionary<string, IReadOnlyList<LocalRetainedMetricObservation>>(StringComparer.Ordinal));

    public static LocalRetainedMetricObservationSnapshotResult Restricted() => new(
        LocalRetainedMetricObservationSnapshotState.Restricted,
        "历史基础指标未通过本地完整性或时效校验；不展示数值。",
        new Dictionary<string, IReadOnlyList<LocalRetainedMetricObservation>>(StringComparer.Ordinal));

    public static LocalRetainedMetricObservationSnapshotResult Verified(
        IReadOnlyDictionary<string, IReadOnlyList<LocalRetainedMetricObservation>> entries) => new(
        LocalRetainedMetricObservationSnapshotState.Verified,
        entries.Count == 0
            ? "暂无可展示的历史基础指标。"
            : $"已载入 {entries.Count:N0} 个身份的历史基础指标；均待口径审计，不构成正式估值。",
        entries);
}

public enum LocalRetainedMetricObservationSnapshotState
{
    Unavailable,
    Restricted,
    Verified,
}

public sealed record LocalRetainedMetricObservation(
    string Metric,
    string DataDate,
    double Value,
    string State);