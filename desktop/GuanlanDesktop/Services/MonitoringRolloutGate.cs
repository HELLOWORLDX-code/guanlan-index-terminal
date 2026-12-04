using GuanlanDesktop.Models;

namespace GuanlanDesktop.Services;

/// <summary>
/// Applies the latest fixed-shape first-five audit as an upper gate on the rollout projection.
/// A pass must be same-day or newer than the latest authenticated monitoring target date. A
/// task-start checkpoint is intentionally excluded: it cannot authorize expansion or valuation.
/// </summary>
public static class MonitoringRolloutGate
{
    /// <summary>
    /// Returns true only when a fixed first-five audit has passed for the latest
    /// authenticated monitoring target date. An empty date preserves the
    /// conservative legacy call behavior; callers that render a current batch
    /// must supply the resolved verified monitoring date.
    /// </summary>
    public static bool HasCurrentPassedAudit(
        LocalMonitoringAuditResult audit,
        string latestMonitoringTradeDate = "")
    {
        ArgumentNullException.ThrowIfNull(audit);
        return audit.State == LocalMonitoringAuditState.Passed
            && (string.IsNullOrEmpty(latestMonitoringTradeDate)
                || string.CompareOrdinal(audit.TradeDate, latestMonitoringTradeDate) >= 0);
    }

    public static LocalMonitoringRolloutStatus Resolve(
        LocalMonitoringRolloutStatus rollout,
        LocalMonitoringAuditResult audit,
        string latestMonitoringTradeDate = "")
    {
        ArgumentNullException.ThrowIfNull(rollout);
        ArgumentNullException.ThrowIfNull(audit);

        var currentAuditPassed = HasCurrentPassedAudit(audit, latestMonitoringTradeDate);
        if (currentAuditPassed || !rollout.DetailText.Contains("MVP20", StringComparison.Ordinal))
        {
            return rollout;
        }

        var auditText = audit.State switch
        {
            LocalMonitoringAuditState.Failed => "首批五本次审计未通过",
            LocalMonitoringAuditState.Restricted => "首批五审计记录未通过完整性校验",
            LocalMonitoringAuditState.Passed when !string.IsNullOrEmpty(latestMonitoringTradeDate) => "首批五最新固定审计早于当前受信监测日期",
            _ => "首批五审计尚未生成",
        };
        return new LocalMonitoringRolloutStatus(
            "当前日更范围：首批五（5 条）待审计复核。",
            $"{auditText}；MVP20（20 条）及后续批次保持受限，不会自动扩大监测范围。正式估值始终关闭。");
    }
}