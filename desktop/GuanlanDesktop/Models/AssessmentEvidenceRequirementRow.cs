namespace GuanlanDesktop.Models;

/// <summary>
/// Value-free status for one field required by a selected index model.  This
/// makes the exact evidence gap visible without carrying a metric value,
/// percentile, score, provider response, or investment conclusion.
/// </summary>
public sealed record AssessmentEvidenceRequirementRow(
    string Metric,
    string StatusText,
    string DetailText)
{
    public string AccessibleName => $"所需字段：{Metric}；状态：{StatusText}；{DetailText}";
}

/// <summary>
/// Bounded result for the per-index field evidence matrix.
/// </summary>
public sealed record AssessmentEvidenceMatrixResult(
    string SummaryText,
    IReadOnlyList<AssessmentEvidenceRequirementRow> Rows);
