using GuanlanDesktop.Services;

namespace GuanlanDesktop.Models;

/// <summary>
/// Presentation-only projection for the verified catalog table. Retained history is rendered
/// as coverage metadata, never as a current market date, price, metric, valuation, or conclusion.
/// </summary>
public sealed record VerifiedCatalogBrowseRow(
    LocalCatalogEntry Entry,
    string ResearchCategory,
    string HistoricalCoverageText)
{
    public string CanonicalId => Entry.CanonicalId;
    public string DisplayName => NativeIdentityRestriction.DisplayName(Entry);
    // The compact catalogue template already renders this secondary label.
    // Use that visible slot for the hold; the signed Entry.Category is unchanged.
    // Optional browsing label only; retain ResearchCategory for the original model context.
    public string? BrowseLabel { get; init; }
    public string Category => IdentityRestricted ? NativeIdentityRestriction.Label : BrowseLabel ?? ResearchCategory;
    private bool IdentityRestricted => NativeIdentityRestriction.IsRestricted(CanonicalId);
    public string MonitoringDateText => IdentityRestricted ? "—" : Entry.MonitoringDateText;
    public string MonitoringText => IdentityRestricted ? NativeIdentityRestriction.Label : Entry.MonitoringText;
    public string ReasonText => IdentityRestricted ? NativeIdentityRestriction.Label : Entry.ReasonText;
    public string ValuationText => IdentityRestricted ? NativeIdentityRestriction.Label : Entry.ValuationText;
    public string SourceText => IdentityRestricted ? NativeIdentityRestriction.Label : Entry.SourceText;

    // These optional cells are populated only from authenticated current observations.
    // Retained history remains coverage metadata and never fills a missing value.
    private string currentPointText = "—", peText = "—", pbText = "—", observationDateText = "—", changeText = "—";
    public string CurrentPointText { get => IdentityRestricted ? "—" : currentPointText; init => currentPointText = value; }
    public string PeText { get => IdentityRestricted ? "—" : peText; init => peText = value; }
    public string PbText { get => IdentityRestricted ? "—" : pbText; init => pbText = value; }
    public string ObservationDateText { get => IdentityRestricted ? "—" : observationDateText; init => observationDateText = value; }
    public string ChangeText { get => IdentityRestricted ? "—" : changeText; init => changeText = value; }

    /// <summary>
    /// Concise Narrator text for the catalog row. It intentionally mirrors only
    /// the already visible identity, coverage and gate fields; no point, metric,
    /// score, percentile or recommendation can enter the accessibility tree here.
    /// </summary>
    public string AccessibleName =>
        IdentityRestricted ? $"{DisplayName}，{CanonicalId}，{NativeIdentityRestriction.Label}" :
        $"{DisplayName}，{Category}，数据日期：{MonitoringDateText}，{HistoricalCoverageText}，更新状态：{MonitoringText}，来源状态：{SourceText}，正式估值：{ValuationText}。{ReasonText}";

    /// <summary>
    /// WinUI's virtualized ListView data peer falls back to the item's string
    /// representation when it has no realized container peer. Keep that
    /// fallback equal to the bounded Narrator text instead of record diagnostics.
    /// </summary>
    public override string ToString() => AccessibleName;

}
