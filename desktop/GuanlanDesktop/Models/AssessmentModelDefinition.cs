namespace GuanlanDesktop.Models;

/// <summary>
/// Immutable, value-free definition for one automatic assessment model family.
/// The definition selects evidence requirements only; it cannot calculate a score,
/// percentile, valuation band, signal, or investment conclusion.
/// </summary>
public sealed record AssessmentModelDefinition(
    string Key,
    string ModelFamily,
    IReadOnlyList<string> RequiredMetrics,
    int MinimumHistoryPoints,
    string Guardrail,
    IReadOnlyList<AssessmentComponent> EvaluationComponents);

/// <summary>
/// One auditable role in a model-family assessment. A component is either a
/// valuation-position input (with a positive weight) or a context gate (weight
/// zero). Context gates can block a formal result but never distort a valuation
/// percentile into a pseudo score.
/// </summary>
public sealed record AssessmentComponent(
    string Metric,
    string Role,
    string Direction,
    int WeightBps);
