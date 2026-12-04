using System.Globalization;
using GuanlanDesktop.Models;

namespace GuanlanDesktop.Services;

/// <summary>
/// Formats only authenticated current monitoring observations for the desktop.
/// This deliberately has no formal-valuation vocabulary or score path: a value
/// remains a receipt-bound monitoring observation until a separate model gate
/// has been closed.
/// </summary>
public static class MonitoringMetricPresentation
{
    private static readonly IReadOnlySet<string> AllowedMetrics =
        new HashSet<string>(StringComparer.Ordinal) { "PE", "PE_TTM", "PB" };

    public static string Build(LocalRuntimeMetricObservationSnapshotResult snapshot, string canonicalId)
    {
        if (IsProhibitedIdentity(canonicalId))
        {
            return "当日基础指标（监测）：该身份受限，不展示数值。";
        }

        if (!snapshot.IsVerified)
        {
            return $"当日基础指标（监测）：{snapshot.StatusText}";
        }

        if (!TryGetDisplayableObservations(snapshot, canonicalId, out var observations, out var dataDate, out var failureText))
        {
            return failureText;
        }

        var values = string.Join(" · ", observations.Select(observation =>
            $"{observation.Metric} {observation.Value.ToString("0.00", CultureInfo.InvariantCulture)}x"));
        return $"当日基础指标（监测）：{values} · 数据日期：{dataDate:yyyy-MM-dd}（已通过本机完整性与回执校验，非正式估值）";
    }

    /// <summary>
    /// Returns a concise current-value line only when the same strict checks as
    /// <see cref="Build"/> pass. A blank result deliberately means that the UI
    /// should use coverage status rather than exposing a warning paragraph.
    /// </summary>
    public static string BuildCompact(LocalRuntimeMetricObservationSnapshotResult snapshot, string canonicalId)
    {
        if (!snapshot.IsVerified
            || !TryGetDisplayableObservations(snapshot, canonicalId, out var observations, out var dataDate, out _))
        {
            return string.Empty;
        }

        var values = string.Join(" · ", observations.Select(observation =>
            $"{observation.Metric} {observation.Value.ToString("0.00", CultureInfo.InvariantCulture)}x"));
        return $"{values} · {dataDate:yyyy-MM-dd}";
    }

    /// <summary>
    /// Returns a value-free aggregate for dashboard and data-centre labels. It
    /// counts only identities that would be safe to show in the detail page.
    /// </summary>
    public static string BuildCoverageStatus(LocalRuntimeMetricObservationSnapshotResult snapshot)
    {
        if (!snapshot.IsVerified)
        {
            return $"当日基础指标监测：{snapshot.StatusText}";
        }

        var eligible = snapshot.Entries
            .Where(entry => TryGetDisplayableObservations(snapshot, entry.Key, out _, out _, out _))
            .ToArray();
        return eligible.Length == 0
            ? "当日基础指标监测：暂无通过本机完整性、回执与同日校验的数据。"
            : $"当日基础指标监测：{eligible.Length:N0} 个身份 / {eligible.Sum(entry => entry.Value.Count):N0} 项已通过本机回执与同日校验（非正式估值）";
    }

    private static bool TryGetDisplayableObservations(
        LocalRuntimeMetricObservationSnapshotResult snapshot,
        string canonicalId,
        out IReadOnlyList<LocalRuntimeMetricObservation> observations,
        out DateOnly dataDate,
        out string failureText)
    {
        observations = [];
        dataDate = default;
        failureText = "当日基础指标（监测）：暂无通过本机完整性与回执校验的当日数值。";
        if (IsProhibitedIdentity(canonicalId))
        {
            failureText = "当日基础指标（监测）：该身份受限，不展示数值。";
            return false;
        }
        if (!snapshot.Entries.TryGetValue(canonicalId, out var raw) || raw.Count == 0)
        {
            return false;
        }
        var ordered = raw.OrderBy(observation => observation.Metric, StringComparer.Ordinal).ToArray();
        var date = ordered[0].DataDate;
        if (ordered.Any(observation => !AllowedMetrics.Contains(observation.Metric)
            || !double.IsFinite(observation.Value)
            || !string.Equals(observation.State, "monitoring_only", StringComparison.Ordinal)
            || !string.Equals(observation.DataDate, date, StringComparison.Ordinal)))
        {
            failureText = "当日基础指标（监测）：字段、日期或状态不一致，不展示数值。";
            return false;
        }
        if (!DateOnly.TryParseExact(date, "yyyyMMdd", CultureInfo.InvariantCulture, DateTimeStyles.None, out dataDate))
        {
            failureText = "当日基础指标（监测）：数据日期无效，不展示数值。";
            return false;
        }
        observations = ordered;
        return true;
    }

    private static bool IsProhibitedIdentity(string canonicalId) =>
        string.IsNullOrWhiteSpace(canonicalId)
        || canonicalId.Contains("930903", StringComparison.Ordinal);
}
