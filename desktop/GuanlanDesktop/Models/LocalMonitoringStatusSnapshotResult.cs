namespace GuanlanDesktop.Models;

/// <summary>
/// A deliberately narrow, signed local projection. It has no price, metric,
/// valuation, provider, receipt, path, or credential field.
/// </summary>
public sealed record LocalMonitoringStatusSnapshotResult(
    LocalMonitoringStatusSnapshotState State,
    string StatusText,
    IReadOnlyDictionary<string, LocalMonitoringStatus> Entries,
    string StatusUpdatedAtText = "状态更新时间：待校验",
    LocalMonitoringRolloutStatus? Rollout = null)
{
    public bool IsVerified => State == LocalMonitoringStatusSnapshotState.Verified;
    public LocalMonitoringRolloutStatus SafeRollout => Rollout ?? LocalMonitoringRolloutStatus.Unavailable();

    public static LocalMonitoringStatusSnapshotResult Unavailable() => new(
        LocalMonitoringStatusSnapshotState.Unavailable,
        "本机监测状态尚未生成；目录与正式估值保持受限。",
        new Dictionary<string, LocalMonitoringStatus>(StringComparer.Ordinal),
        Rollout: LocalMonitoringRolloutStatus.Unavailable());

    public static LocalMonitoringStatusSnapshotResult Restricted() => new(
        LocalMonitoringStatusSnapshotState.Restricted,
        "本机监测状态未通过完整性或时效校验；目录与正式估值保持受限。",
        new Dictionary<string, LocalMonitoringStatus>(StringComparer.Ordinal),
        Rollout: LocalMonitoringRolloutStatus.Unavailable());

    public static LocalMonitoringStatusSnapshotResult Verified(
        IReadOnlyDictionary<string, LocalMonitoringStatus> entries,
        string statusUpdatedAtText,
        LocalMonitoringRolloutStatus? rollout = null) => new(
            LocalMonitoringStatusSnapshotState.Verified,
            "本机监测状态已校验；仅显示状态与日期，正式估值保持关闭。",
            entries,
            statusUpdatedAtText,
            rollout ?? LocalMonitoringRolloutStatus.Unavailable());
}

public enum LocalMonitoringStatusSnapshotState
{
    Unavailable,
    Restricted,
    Verified,
}

public sealed record LocalMonitoringStatus(
    string MonitoringText,
    string ReasonText,
    string TargetTradeDate,
    string LastValidTradeDate = "",
    int RetryCount = 0);

/// <summary>
/// Signed, value-free projection of staged local monitoring. It intentionally
/// exposes only fixed Chinese progress text; no market, provider, receipt,
/// route code, filesystem or credential detail reaches the desktop surface.
/// </summary>
public sealed record LocalMonitoringRolloutStatus(string StatusText, string DetailText)
{
    public static LocalMonitoringRolloutStatus Unavailable() => new(
        "分批推进状态待校验",
        "未获得经本机完整性校验的分批推进状态；不会自动扩大监测范围。"
    );
}
