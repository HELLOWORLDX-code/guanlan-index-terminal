namespace GuanlanDesktop.Models;

/// <summary>
/// Bounded local indication that the scheduled first-five audit wrapper started.
/// This is never an audit pass, does not expose provider/database information,
/// and cannot authorize monitoring expansion or formal valuation.
/// </summary>
public sealed record LocalMonitoringAuditCheckpointResult(
    LocalMonitoringAuditCheckpointState State,
    string StatusText,
    string TradeDate)
{
    public static LocalMonitoringAuditCheckpointResult Unavailable() => new(
        LocalMonitoringAuditCheckpointState.Unavailable,
        "尚未检测到本机首批五审计启动标记。",
        string.Empty);

    public static LocalMonitoringAuditCheckpointResult Detected(string tradeDate) => new(
        LocalMonitoringAuditCheckpointState.Detected,
        $"已检测到 {FormatDate(tradeDate)} 首批五审计启动标记，正在等待固定审计结果；不代表审计通过。",
        tradeDate);

    public static LocalMonitoringAuditCheckpointResult Restricted() => new(
        LocalMonitoringAuditCheckpointState.Restricted,
        "首批五审计启动标记未通过格式校验；审计结果保持受限。",
        string.Empty);

    private static string FormatDate(string compactDate) =>
        compactDate.Length == 8
            ? $"{compactDate[..4]}-{compactDate[4..6]}-{compactDate[6..]}"
            : "待校验";
}

public enum LocalMonitoringAuditCheckpointState
{
    Unavailable,
    Detected,
    Restricted,
}