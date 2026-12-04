using GuanlanDesktop.Models;

namespace GuanlanDesktop.Services;

/// <summary>
/// Presentation-only hold, not a catalogue rewrite or a source-admission policy.
/// The five IDs remain held even before the backend contract is installed.
/// Removing a hold requires a separately reviewed code/contract release.
/// </summary>
public static class NativeIdentityRestriction
{
    public const string BackendContractSha256 = "E1570DF4798ED2B79D37CEFD5D7D68CDFBCD0B500D77C649994542D1C247B486";
    public const string Label = "身份待核验";
    public const string Missing = "—";

    public static bool IsRestricted(string? desktopId) => desktopId is
        "000995SH" or "000998SH" or "931052SH" or "931071SH" or "931079SH";

    public static string DisplayName(LocalCatalogEntry entry) =>
        IsRestricted(entry.CanonicalId) ? entry.CanonicalId : entry.DisplayName;

    public static LocalCatalogEntry Present(LocalCatalogEntry entry) =>
        !IsRestricted(entry.CanonicalId) ? entry : entry with
        {
            DisplayName = entry.CanonicalId,
            MonitoringText = Label, ValuationText = Label, SourceText = Label,
            ReasonText = Label, MonitoringDateText = Missing,
        };
}
