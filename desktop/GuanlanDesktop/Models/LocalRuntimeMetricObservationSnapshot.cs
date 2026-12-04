namespace GuanlanDesktop.Models;

/// <summary>
/// A DPAPI/HMAC-authenticated local projection of current monitoring metrics.
/// These observations are not formal valuation input and never imply a score,
/// percentile, valuation band, or investment conclusion.
/// </summary>
public sealed record LocalRuntimeMetricObservationSnapshotResult(
    LocalRuntimeMetricObservationSnapshotState State,
    string StatusText,
    IReadOnlyDictionary<string, IReadOnlyList<LocalRuntimeMetricObservation>> Entries)
{
    public bool IsVerified => State == LocalRuntimeMetricObservationSnapshotState.Verified;

    public static LocalRuntimeMetricObservationSnapshotResult Unavailable() => new(
        LocalRuntimeMetricObservationSnapshotState.Unavailable,
        "当日基础指标监测状态尚未生成；不展示数值。",
        new Dictionary<string, IReadOnlyList<LocalRuntimeMetricObservation>>(StringComparer.Ordinal));

    public static LocalRuntimeMetricObservationSnapshotResult Restricted() => new(
        LocalRuntimeMetricObservationSnapshotState.Restricted,
        "当日基础指标监测状态未通过本地完整性校验；不展示数值。",
        new Dictionary<string, IReadOnlyList<LocalRuntimeMetricObservation>>(StringComparer.Ordinal));

    public static LocalRuntimeMetricObservationSnapshotResult Verified(
        IReadOnlyDictionary<string, IReadOnlyList<LocalRuntimeMetricObservation>> entries) => new(
        LocalRuntimeMetricObservationSnapshotState.Verified,
        entries.Count == 0
            ? "暂无可展示的基础指标监测值。"
            : $"已载入 {entries.Count:N0} 个身份的基础指标监测值；不构成正式估值。",
        entries);
}

public enum LocalRuntimeMetricObservationSnapshotState
{
    Unavailable,
    Restricted,
    Verified,
}

public sealed record LocalRuntimeMetricObservation(
    string Metric,
    string DataDate,
    double Value,
    string State);
