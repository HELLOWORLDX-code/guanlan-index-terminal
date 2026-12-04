namespace GuanlanDesktop.Models;

/// <summary>
/// A value-free, per-index worklist row. It makes missing evidence visible
/// without implying that any monitoring, metric, history or research evidence
/// has opened a formal valuation result.
/// </summary>
public sealed record DataCompletionBrowseRow(
    LocalCatalogEntry Entry,
    string ResearchCategory,
    string ModelFamily,
    string AssessmentRouteId,
    string MonitoringText,
    string FirstFiveAuditText,
    string MetricGateText,
    string HistoryGateText,
    string ResearchEvidenceText,
    string NextActionText,
    int WorkPriority)
{
    public string IdentityText => $"{Entry.DisplayName} 路 {Entry.CanonicalId}";

    public string AccessibleName =>
        $"{IdentityText}；研究分类：{ResearchCategory}；自动模型：{ModelFamily}；模型路由：{AssessmentRouteId}；{MonitoringText}；{FirstFiveAuditText}；{MetricGateText}；{HistoryGateText}；{ResearchEvidenceText}；下一步：{NextActionText}";
}
