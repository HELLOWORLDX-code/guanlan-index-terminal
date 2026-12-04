namespace GuanlanDesktop.Models;

/// <summary>
/// Value-free, aggregate projection of one registered automatic-assessment
/// model. It is built from the verified local catalogue and registry only.
/// No market observations, scores, percentiles, valuation bands, or provider
/// records are carried into this projection.
/// </summary>
public sealed record AssessmentModelFactoryRow(
    string ModelFamily,
    int RoutedIdentityCount,
    string RequiredEvidenceText,
    string MethodText,
    string GuardrailText,
    string FormalGateText)
{
    public string RoutedIdentityText => $"{RoutedIdentityCount:N0} 个已登记身份";

    public string AccessibleName =>
        $"{ModelFamily}；覆盖：{RoutedIdentityText}；所需证据：{RequiredEvidenceText}；自动评估方法：{MethodText}；规则边界：{GuardrailText}；{FormalGateText}";
}
