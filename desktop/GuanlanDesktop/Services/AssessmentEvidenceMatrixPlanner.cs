using GuanlanDesktop.Models;

namespace GuanlanDesktop.Services;

/// <summary>
/// Projects a verified field-coverage envelope into an analyst-readable,
/// per-index requirement matrix.  The projection remains value-free and
/// cannot alter a model, source, history, or formal-valuation gate.
/// </summary>
public static class AssessmentEvidenceMatrixPlanner
{
    public static AssessmentEvidenceMatrixResult Create(
        string canonicalId,
        AutomaticAssessmentPlan plan,
        LocalMetricCoverageSnapshot metricCoverage)
    {
        ArgumentException.ThrowIfNullOrWhiteSpace(canonicalId);
        ArgumentNullException.ThrowIfNull(plan);
        ArgumentNullException.ThrowIfNull(metricCoverage);

        if (!plan.IsModelRegistered)
        {
            return new AssessmentEvidenceMatrixResult(
                "字段证据矩阵：该身份尚未登记可审计模型，因此不开始字段匹配。",
                Array.Empty<AssessmentEvidenceRequirementRow>());
        }

        if (plan.RequiredMetrics.Count == 0)
        {
            return new AssessmentEvidenceMatrixResult(
                "字段证据矩阵：当前模型未登记字段清单；正式估值保持关闭。",
                Array.Empty<AssessmentEvidenceRequirementRow>());
        }

        if (!metricCoverage.IsVerified)
        {
            var restricted = plan.RequiredMetrics
                .Select(metric => new AssessmentEvidenceRequirementRow(
                    metric,
                    "覆盖摘要未校验",
                    "本机字段覆盖包未通过完整性校验；不会将任何字段作为自动评估输入。"))
                .ToArray();
            return new AssessmentEvidenceMatrixResult(
                $"字段证据矩阵：{restricted.Length:N0} 项所需字段均按受限处理；正式估值保持关闭。",
                restricted);
        }

        metricCoverage.Entries.TryGetValue(canonicalId, out var entry);
        var rows = plan.RequiredMetrics
            .Select(metric => CreateRow(metric, plan, entry))
            .ToArray();
        var definitionVerified = rows.Count(row => string.Equals(row.StatusText, "定义已核验", StringComparison.Ordinal));
        var pendingDefinition = rows.Count(row => string.Equals(row.StatusText, "字段名待口径", StringComparison.Ordinal));
        var definitionMismatch = rows.Count(row => string.Equals(row.StatusText, "口径不匹配", StringComparison.Ordinal));
        var missing = rows.Length - definitionVerified - pendingDefinition - definitionMismatch;
        return new AssessmentEvidenceMatrixResult(
            $"字段证据矩阵：定义已核验 {definitionVerified:N0} 项；字段名待口径 {pendingDefinition:N0} 项；口径不匹配 {definitionMismatch:N0} 项；尚无覆盖 {missing:N0} 项。字段门禁仍独立于正式估值。",
            rows);
    }

    private static AssessmentEvidenceRequirementRow CreateRow(string metric, AutomaticAssessmentPlan plan, LocalMetricCoverage? entry)
    {
        if (entry is null)
        {
            return new AssessmentEvidenceRequirementRow(
                metric,
                "尚无覆盖",
                "该指数尚无经本机完整性校验的字段覆盖记录。" );
        }

        var fieldPresent = entry.FieldNames.Contains(metric, StringComparer.OrdinalIgnoreCase);
        if (!fieldPresent)
        {
            return new AssessmentEvidenceRequirementRow(
                metric,
                "尚无覆盖",
                "该模型字段未出现在该指数的受信字段覆盖中。" );
        }

        if (!entry.HasVerifiedDefinitionEvidence
            || !entry.FieldEvidenceByName.TryGetValue(metric, out var evidence)
            || string.IsNullOrWhiteSpace(evidence.DefinitionId)
            || string.IsNullOrWhiteSpace(evidence.Unit)
            || string.IsNullOrWhiteSpace(evidence.PriceVariant)
            || string.IsNullOrWhiteSpace(evidence.SourceReceiptDigest))
        {
            return new AssessmentEvidenceRequirementRow(
                metric,
                "字段名待口径",
                "字段名称已保留，但定义、单位、PR/TR 或来源回执尚未通过逐字段校验。" );
        }

        if (AutomaticAssessmentPlanner.TryGetRequiredDefinitionId(plan.AssessmentRouteId, metric, out var requiredDefinitionId)
            && !string.Equals(evidence.DefinitionId, requiredDefinitionId, StringComparison.Ordinal))
        {
            return new AssessmentEvidenceRequirementRow(
                metric,
                "口径不匹配",
                $"已核验字段定义为 {evidence.DefinitionId}；该指数模型要求 {requiredDefinitionId}。不会作为自动评估输入。" );
        }

        return new AssessmentEvidenceRequirementRow(
            metric,
            "定义已核验",
            "定义、单位、PR/TR 与来源回执均已通过本机字段校验；正式估值仍需其他独立门禁。" );
    }
}
