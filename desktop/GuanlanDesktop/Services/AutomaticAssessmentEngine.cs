using GuanlanDesktop.Models;

namespace GuanlanDesktop.Services;

/// <summary>
/// Calculates a model-specific valuation-position result only after the caller
/// passed the per-index formal gate. It consumes normalized percentiles and
/// context-gate evidence, never raw prices, database rows, source text,
/// network data, or credentials.
/// </summary>
public static class AutomaticAssessmentEngine
{
    // v2 fixes the valuation-position orientation: 0 represents historically
    // lower valuation and 100 represents historically higher valuation across
    // every registered model family. Persist this with any future formal
    // result so a historical row never silently changes meaning.
    public const string PositionSemanticsVersion = "valuation-position.v2";

    public static AutomaticAssessmentResult TryCalculate(
        AutomaticAssessmentPlan plan,
        IEnumerable<AssessmentEvidence> evidence)
    {
        ArgumentNullException.ThrowIfNull(plan);
        ArgumentNullException.ThrowIfNull(evidence);

        if (!plan.IsFormalEvaluationEligible)
        {
            return Restricted(plan, "正式估值门禁未关闭");
        }

        var components = plan.EvaluationComponents;
        if (components.Count == 0 || components.All(component => component.Role != "valuation"))
        {
            return Restricted(plan, "该模型尚未登记经核验的定量估值结构");
        }

        var expectedMetrics = components.Select(component => component.Metric).ToHashSet(StringComparer.Ordinal);
        var supplied = new Dictionary<string, AssessmentEvidence>(StringComparer.Ordinal);
        foreach (var item in evidence)
        {
            if (string.IsNullOrWhiteSpace(item.Metric)
                || !expectedMetrics.Contains(item.Metric)
                || !supplied.TryAdd(item.Metric, item))
            {
                return Restricted(plan, "自动评估证据集合与该指数模型不一致");
            }
        }

        if (supplied.Count != expectedMetrics.Count)
        {
            return Restricted(plan, "该指数缺少自动评估所需证据");
        }

        var weightedScore = 0d;
        var totalWeight = 0;
        foreach (var component in components)
        {
            var item = supplied[component.Metric];
            if (component.Role == "context")
            {
                if (!item.ContextVerified || item.HistoricalPercentile is not null)
                {
                    return Restricted(plan, $"上下文核验未通过：{component.Metric}");
                }

                continue;
            }

            if (!item.ContextVerified
                || item.HistoricalPercentile is not { } percentile
                || !double.IsFinite(percentile)
                || percentile is < 0 or > 100)
            {
                return Restricted(plan, $"估值位置证据无效：{component.Metric}");
            }

            var contribution = component.Direction switch
            {
                // The published PositionScore is a valuation *position*:
                // 0 means historically lower valuation and 100 historically
                // higher valuation. A high PE/PB/PS percentile is therefore
                // directly high, while a high dividend-yield percentile is
                // the inverse because it indicates a lower valuation.
                "lower_is_cheaper" => percentile,
                "higher_is_cheaper" => 100d - percentile,
                _ => double.NaN,
            };
            if (!double.IsFinite(contribution))
            {
                return Restricted(plan, $"估值方向未登记：{component.Metric}");
            }

            weightedScore += contribution * component.WeightBps;
            totalWeight += component.WeightBps;
        }

        if (totalWeight != 10_000)
        {
            return Restricted(plan, "估值结构权重未闭合");
        }

        var score = Math.Round(weightedScore / totalWeight, 1, MidpointRounding.AwayFromZero);
        return new AutomaticAssessmentResult(
            true,
            score,
            $"估值位置：{score:0.0}/100（0 为历史较低估值位置，100 为历史较高估值位置）",
            string.Empty,
            PositionSemanticsVersion,
            plan.AssessmentRouteId,
            plan.ModelVersion);
    }

    private static AutomaticAssessmentResult Restricted(AutomaticAssessmentPlan plan, string reason) =>
        new(false, null, "自动评估受限", reason, PositionSemanticsVersion, plan.AssessmentRouteId, plan.ModelVersion);
}
