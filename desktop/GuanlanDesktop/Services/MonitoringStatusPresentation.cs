using GuanlanDesktop.Models;

namespace GuanlanDesktop.Services;

/// <summary>
/// Formats the monitored-date line without allowing a failed target date to be
/// mistaken for an accepted market observation. This surface is identity and
/// status only; it never reads a price, metric, provider response, or database.
/// </summary>
public static class MonitoringStatusPresentation
{
    public static string FormatDataDate(LocalCatalogEntry entry)
    {
        ArgumentNullException.ThrowIfNull(entry);
        if (string.IsNullOrWhiteSpace(entry.MonitoringDateText) || entry.MonitoringDateText == "—")
        {
            return string.Empty;
        }

        return string.Equals(entry.MonitoringText, "已更新（监测）", StringComparison.Ordinal)
            ? $"监测数据日期：{entry.MonitoringDateText}（仅监测状态，非正式估值）"
            : $"监测目标日期：{entry.MonitoringDateText}（{entry.MonitoringText}；当日未形成已接受数据）";
    }
}
