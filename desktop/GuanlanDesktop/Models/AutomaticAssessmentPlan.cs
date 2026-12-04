namespace GuanlanDesktop.Models;

/// <summary>
/// A value-free assessment plan selected for one verified index identity.
/// It describes which model family and evidence are required; it is not a
/// valuation score, percentile, trading signal, or investment conclusion.
/// </summary>
public sealed record AutomaticAssessmentPlan(
    string ModelFamily,
    string AssessmentMethod,
    string ModelVersion,
    IReadOnlyList<string> RequiredMetrics,
    int MinimumHistoryPoints,
    string Guardrail,
    string ReadinessText,
    string AssessmentState,
    IReadOnlyList<string> BlockingGates,
    bool IsModelRegistered,
    bool HasRequiredMetricCoverage,
    bool HasRequiredHistoricalCoverage,
    bool IsFormalEvaluationEligible)
{
    /// <summary>
    /// Explains the controlled path that selected this model. It is deliberately
    /// separate from the model family so an operator can see whether a route was
    /// set by an exact identity, a signed catalogue category, or a reviewed name
    /// taxonomy refinement.
    /// </summary>
    public string RoutingBasis { get; init; } = "未登记";

    /// <summary>
    /// Stable, registry-backed route identifier for this identity's assessment
    /// blueprint. It distinguishes, for example, the CSI 300 and CSI 500
    /// broad-market plans even though both are broad-market research.
    /// </summary>
    public string AssessmentRouteId { get; init; } = "unregistered";

    /// <summary>
    /// The per-model, hash-anchored evaluation blueprint. It contains metric
    /// roles and directions only, never metric values or an unverified score.
    /// </summary>
    public IReadOnlyList<AssessmentComponent> EvaluationComponents { get; init; } = Array.Empty<AssessmentComponent>();
}
