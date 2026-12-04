using System.Globalization;
using System.Text.RegularExpressions;
using GuanlanDesktop.Models;

namespace GuanlanDesktop.Services;

/// <summary>
/// Resolves the text-only first-five audit display. A task-start checkpoint is informational:
/// it may describe a newer natural run waiting for a fixed audit, but it never replaces a
/// restricted audit and never participates in rollout or valuation decisions.
/// </summary>
public static class MonitoringAuditDisplay
{
    private static readonly Regex TradeDatePattern = new("^[0-9]{8}$", RegexOptions.CultureInvariant | RegexOptions.Compiled);

    public static string ResolveLatestTargetTradeDate(LocalMonitoringStatusSnapshotResult monitoring)
    {
        if (!monitoring.IsVerified)
        {
            return string.Empty;
        }

        return monitoring.Entries.Values
            .Select(entry => entry.TargetTradeDate)
            .Where(IsValidTradeDate)
            .DefaultIfEmpty(string.Empty)
            .Max(StringComparer.Ordinal) ?? string.Empty;
    }

    public static string ResolveStatusText(
        LocalMonitoringAuditResult audit,
        LocalMonitoringAuditCheckpointResult checkpoint,
        string latestMonitoringTradeDate = "")
    {
        if (audit.State == LocalMonitoringAuditState.Restricted)
        {
            return audit.StatusText;
        }

        if (checkpoint.State == LocalMonitoringAuditCheckpointState.Detected
            && (audit.State == LocalMonitoringAuditState.Unavailable
                || string.CompareOrdinal(checkpoint.TradeDate, audit.TradeDate) > 0)
            && (string.IsNullOrEmpty(latestMonitoringTradeDate)
                || string.CompareOrdinal(checkpoint.TradeDate, latestMonitoringTradeDate) >= 0))
        {
            return checkpoint.StatusText;
        }

        if (IsValidTradeDate(latestMonitoringTradeDate)
            && (string.IsNullOrEmpty(audit.TradeDate)
                || string.CompareOrdinal(audit.TradeDate, latestMonitoringTradeDate) < 0))
        {
            return $"最近固定审计仅截至 {FormatDate(audit.TradeDate)}；当前受信监测日期为 {FormatDate(latestMonitoringTradeDate)}，尚未获得同日审计结果。MVP20 及正式估值保持受限。";
        }

        return audit.StatusText;
    }

    private static bool IsValidTradeDate(string value) =>
        TradeDatePattern.IsMatch(value)
        && DateOnly.TryParseExact(value, "yyyyMMdd", CultureInfo.InvariantCulture, DateTimeStyles.None, out _);

    private static string FormatDate(string compactDate) =>
        compactDate.Length == 8
            ? $"{compactDate[..4]}-{compactDate[4..6]}-{compactDate[6..]}"
            : "待校验";
}