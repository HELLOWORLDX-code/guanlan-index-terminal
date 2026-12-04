using System.Globalization;
using GuanlanDesktop.Models;

namespace GuanlanDesktop.Services;

/// <summary>
/// Adds dated, authenticated monitoring values to the catalog's identity projection.
/// PE means PE-TTM on this surface. No historical fallback or valuation calculation is used.
/// </summary>
public static class VerifiedCatalogMarketPresentation
{
    private const string Missing = "—";

    public static VerifiedCatalogBrowseRow Apply(
        VerifiedCatalogBrowseRow row,
        LocalMonitoringMarketSnapshotResult market,
        LocalRuntimeMetricObservationSnapshotResult metrics)
    {
        // Reset every cell so a subsequent restricted refresh cannot retain old values.
        var result = row with
        {
            CurrentPointText = Missing,
            PeText = Missing,
            PbText = Missing,
            ObservationDateText = Missing,
            ChangeText = Missing,
        };
        if (NativeIdentityRestriction.IsRestricted(row.CanonicalId)
            || string.IsNullOrWhiteSpace(row.CanonicalId)
            || row.CanonicalId.Contains("930903", StringComparison.Ordinal)
            || !market.IsVerified
            || !market.Entries.TryGetValue(row.CanonicalId, out var point)
            || !DateOnly.TryParseExact(point.DataDate, "yyyyMMdd", CultureInfo.InvariantCulture,
                DateTimeStyles.None, out var dataDate)
            || !double.IsFinite(point.Close) || point.Close <= 0d
            || !double.IsFinite(point.PreviousClose) || point.PreviousClose <= 0d
            || !double.IsFinite(point.PercentChange))
        {
            return result;
        }

        result = result with
        {
            CurrentPointText = point.Close.ToString("N2", CultureInfo.InvariantCulture),
            ObservationDateText = dataDate.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture),
            ChangeText = point.PercentChange.ToString("+0.00;-0.00;0.00", CultureInfo.InvariantCulture) + "%",
        };
        if (!metrics.IsVerified
            || !metrics.Entries.TryGetValue(row.CanonicalId, out var observations)
            || observations.Count == 0
            || observations.Any(item => item.Metric is not ("PE" or "PE_TTM" or "PB")
                || !double.IsFinite(item.Value)
                || (item.Metric == "PB" && item.Value <= 0d)
                || !string.Equals(item.State, "monitoring_only", StringComparison.Ordinal)
                || !string.Equals(item.DataDate, point.DataDate, StringComparison.Ordinal))
            || observations.Select(item => item.Metric).Distinct(StringComparer.Ordinal).Count() != observations.Count)
        {
            return result;
        }

        return result with
        {
            PeText = FormatMetric(observations.FirstOrDefault(item => item.Metric == "PE_TTM")),
            PbText = FormatMetric(observations.FirstOrDefault(item => item.Metric == "PB")),
        };
    }

    private static string FormatMetric(LocalRuntimeMetricObservation? observation) =>
        observation is null ? Missing : observation.Value.ToString("0.00", CultureInfo.InvariantCulture) + "x";
}
