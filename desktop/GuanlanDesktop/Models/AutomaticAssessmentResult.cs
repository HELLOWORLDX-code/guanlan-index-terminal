namespace GuanlanDesktop.Models;

/// <summary>
/// A value-free, already-normalized input to the automatic assessment engine.
/// Percentiles are accepted only for a valuation-position component. Context
/// components express a separately verified pass/fail gate and cannot be
/// smuggled into the numerical position score.
/// </summary>
public sealed record AssessmentEvidence(
    string Metric,
    double? HistoricalPercentile,
    bool ContextVerified);

/// <summary>
/// Bounded output of a formal assessment attempt. PositionScore means only
/// 0 = historically lower valuation position and 100 = historically higher
/// valuation position; it is never an investment recommendation.
/// </summary>
public sealed record AutomaticAssessmentResult(
    bool IsCalculated,
    double? PositionScore,
    string StatusText,
    string RestrictedReason,
    string PositionSemanticsVersion,
    string AssessmentRouteId,
    string ModelVersion);
