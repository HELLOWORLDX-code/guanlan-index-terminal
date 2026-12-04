using GuanlanDesktop.Models;

namespace GuanlanDesktop.Services;

// Use only cells admitted by VerifiedCatalogMarketPresentation. Coverage counts,
// model registration and retained values cannot make an index valuation-ready.
public static class CatalogAvailability
{
    public static bool HasIndicators(VerifiedCatalogBrowseRow row) =>
        !NativeIdentityRestriction.IsRestricted(row.CanonicalId)
        && !row.CanonicalId.Contains("930903", StringComparison.Ordinal)
        && row.CurrentPointText != "—" && row.ObservationDateText != "—"
        && (row.PeText != "—" || row.PbText != "—");

    public static IReadOnlyList<VerifiedCatalogBrowseRow> Order(
        IEnumerable<VerifiedCatalogBrowseRow> rows, bool indicatorsOnly) => rows
        .Where(row => !indicatorsOnly || HasIndicators(row))
        .OrderByDescending(HasIndicators)
        .ThenBy(row => row.CurrentPointText == "—")
        .ThenBy(row => row.CanonicalId == "000300" ? 0 : row.CanonicalId == "000905" ? 1 : 2)
        .ThenBy(row => row.CanonicalId, StringComparer.Ordinal)
        .ToArray();
}
