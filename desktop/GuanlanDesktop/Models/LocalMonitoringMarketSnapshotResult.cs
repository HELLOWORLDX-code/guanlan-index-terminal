namespace GuanlanDesktop.Models;

/// <summary>
/// A receipt-bound, monitoring-only market projection.  It is deliberately
/// separate from formal valuation: no PE/PB, percentile, score, band or
/// recommendation can enter this model.
/// </summary>
public sealed record LocalMonitoringMarketSnapshotResult(
    LocalMonitoringMarketSnapshotState State,
    string StatusText,
    IReadOnlyDictionary<string, LocalMonitoringMarketPoint> Entries)
{
    public bool IsVerified => State == LocalMonitoringMarketSnapshotState.Verified;

    public static LocalMonitoringMarketSnapshotResult Unavailable() => new(
        LocalMonitoringMarketSnapshotState.Unavailable,
        "当日监测点位尚未生成；不显示未经回执校验的行情。",
        new Dictionary<string, LocalMonitoringMarketPoint>(StringComparer.Ordinal));

    public static LocalMonitoringMarketSnapshotResult Restricted() => new(
        LocalMonitoringMarketSnapshotState.Restricted,
        "当日监测点位未通过完整性、时效或回执校验；不显示行情。",
        new Dictionary<string, LocalMonitoringMarketPoint>(StringComparer.Ordinal));

    public static LocalMonitoringMarketSnapshotResult Verified(IReadOnlyDictionary<string, LocalMonitoringMarketPoint> entries) => new(
        LocalMonitoringMarketSnapshotState.Verified,
        entries.Count == 0 ? "暂无通过回执校验的当日监测点位。" : $"已校验 {entries.Count:N0} 条监测点位；正式估值仍关闭。",
        entries);
}

public enum LocalMonitoringMarketSnapshotState
{
    Unavailable,
    Restricted,
    Verified,
}

public sealed record LocalMonitoringMarketPoint(
    string DataDate,
    double Close,
    double PreviousClose,
    double PercentChange);
