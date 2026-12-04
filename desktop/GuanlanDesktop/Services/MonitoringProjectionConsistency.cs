using GuanlanDesktop.Models;
using System.Globalization;

namespace GuanlanDesktop.Services;

/// <summary>
/// Detects a bounded cross-envelope timing mismatch without merging the two
/// sources. A newer receipt-bound market date is never sufficient to promote
/// an older status row to "updated"; the shell must wait for the controlled
/// status refresh before exposing the point.
/// </summary>
public static class MonitoringProjectionConsistency
{
    public static bool HasNewerVerifiedMarketThanStatus(
        LocalMonitoringStatusSnapshotResult statusSnapshot,
        LocalMonitoringMarketSnapshotResult marketSnapshot,
        string canonicalId)
    {
        ArgumentNullException.ThrowIfNull(statusSnapshot);
        ArgumentNullException.ThrowIfNull(marketSnapshot);
        ArgumentException.ThrowIfNullOrWhiteSpace(canonicalId);

        if (!TryGetComparableEntries(statusSnapshot, marketSnapshot, canonicalId, out var status, out var market))
        {
            return false;
        }

        return string.CompareOrdinal(market.DataDate, status.TargetTradeDate) > 0;
    }

    /// <summary>
    /// The only condition under which a market point may be displayed. It is
    /// intentionally stricter than either envelope's individual integrity
    /// check: the status must affirm an update for the exact same valid trade
    /// date as the receipt-bound market point.
    /// </summary>
    public static bool CanDisplayCurrentMarketPoint(
        LocalMonitoringStatusSnapshotResult statusSnapshot,
        LocalMonitoringMarketSnapshotResult marketSnapshot,
        string canonicalId)
    {
        if (!TryGetComparableEntries(statusSnapshot, marketSnapshot, canonicalId, out var status, out var market))
        {
            return false;
        }

        return string.Equals(status.MonitoringText, "已更新（监测）", StringComparison.Ordinal)
            && string.Equals(status.TargetTradeDate, market.DataDate, StringComparison.Ordinal);
    }

    private static bool TryGetComparableEntries(
        LocalMonitoringStatusSnapshotResult statusSnapshot,
        LocalMonitoringMarketSnapshotResult marketSnapshot,
        string canonicalId,
        out LocalMonitoringStatus status,
        out LocalMonitoringMarketPoint market)
    {
        status = default!;
        market = default!;
        ArgumentNullException.ThrowIfNull(statusSnapshot);
        ArgumentNullException.ThrowIfNull(marketSnapshot);
        ArgumentException.ThrowIfNullOrWhiteSpace(canonicalId);

        if (!statusSnapshot.IsVerified
            || !marketSnapshot.IsVerified
            || !statusSnapshot.Entries.TryGetValue(canonicalId, out var candidateStatus)
            || candidateStatus is null
            || !marketSnapshot.Entries.TryGetValue(canonicalId, out var candidateMarket)
            || candidateMarket is null
            || !IsTradeDate(candidateStatus.TargetTradeDate)
            || !IsTradeDate(candidateMarket.DataDate))
        {
            return false;
        }

        status = candidateStatus;
        market = candidateMarket;
        return true;
    }

    private static bool IsTradeDate(string value) =>
        value.Length == 8
        && DateOnly.TryParseExact(value, "yyyyMMdd", CultureInfo.InvariantCulture, DateTimeStyles.None, out _);
}
