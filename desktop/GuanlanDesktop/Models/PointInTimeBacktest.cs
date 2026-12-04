namespace GuanlanDesktop.Models;

/// <summary>
/// A single formal valuation-position observation used by a future local backtest.  The value is
/// meaningful only with the exact model and same-definition lineage recorded alongside it.
/// </summary>
public sealed record PointInTimeValuationSignal(
    DateOnly Date,
    double PositionScore,
    string ModelVersion,
    string DefinitionLineageDigest);

/// <summary>
/// A verified price observation for one fixed price/total-return definition.  This engine does
/// not mix price definitions or silently substitute a different series.
/// </summary>
public sealed record PointInTimeMarketPoint(DateOnly Date, double Close);

/// <summary>
/// Strict, caller-supplied inputs for a local point-in-time valuation backtest.  It is deliberately
/// independent of SQLite, network sources and UI state so a production data reader must prove all
/// evidence gates before invoking it.
/// </summary>
public sealed record PointInTimeBacktestRequest(
    string CanonicalId,
    bool IsFormalValuationEligible,
    string ModelVersion,
    string DefinitionLineageDigest,
    string PriceDefinitionId,
    DateOnly AsOfDate,
    int HoldingSessions,
    double BuyAtOrBelowPosition,
    int MinimumCompletedTrades,
    IReadOnlyList<PointInTimeValuationSignal> Signals,
    IReadOnlyList<PointInTimeMarketPoint> MarketPoints);

/// <summary>
/// A completed non-overlapping holding interval.  Entry is always the first available market
/// session strictly after the valuation signal, preventing same-close look-ahead execution.
/// </summary>
public sealed record PointInTimeBacktestTrade(
    DateOnly SignalDate,
    DateOnly EntryDate,
    DateOnly ExitDate,
    double Return);

/// <summary>
/// Output for a point-in-time backtest.  No numeric field is populated when any formal gate or
/// data lineage rule fails, so callers cannot render a partial result as a strategy conclusion.
/// </summary>
public sealed record PointInTimeBacktestResult(
    bool IsCalculated,
    int CompletedTrades,
    double? AverageReturn,
    double? WinRate,
    double? AnnualizedReturn,
    double? MaximumDrawdown,
    double? SharpeRatio,
    IReadOnlyList<PointInTimeBacktestTrade> Trades,
    string StatusText,
    string RestrictedReason);
