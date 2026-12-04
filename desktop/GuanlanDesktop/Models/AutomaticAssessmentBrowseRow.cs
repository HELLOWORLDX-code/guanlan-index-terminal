namespace GuanlanDesktop.Models;

/// <summary>
/// Value-free projection of an identity's automatic-assessment route and gates.
/// It intentionally contains no market point, metric value, percentile, score,
/// valuation band, recommendation, provider response, or credential.
/// </summary>
public sealed record AutomaticAssessmentBrowseRow(
    LocalCatalogEntry Entry,
    string ResearchCategory,
    string ModelText,
    string FieldGateText,
    string HistoryGateText,
    string FormalGateText)
{
    public string IdentityText => $"{Entry.DisplayName} · {Entry.CanonicalId}";

    /// <summary>
    /// Controlled Chinese narration for the assessment-route list. Keeping this
    /// separate from <see cref="ToString"/> prevents assistive technology from
    /// exposing an implementation type name instead of the route and its gates.
    /// </summary>
    public string AccessibleName =>
        $"{IdentityText}；研究分类：{ResearchCategory}；模型：{ModelText}；{FieldGateText}；{HistoryGateText}；{FormalGateText}";
}
