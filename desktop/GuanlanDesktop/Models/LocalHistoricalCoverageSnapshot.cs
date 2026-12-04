namespace GuanlanDesktop.Models;

/// <summary>
/// An integrity-checked coverage summary for retained local history. It deliberately contains
/// dates and counts only: it does not promote an un-audited close, metric, valuation, or signal.
/// </summary>
public sealed record LocalHistoricalCoverageSnapshot(
    bool IsVerified,
    string StatusText,
    IReadOnlyDictionary<string, LocalHistoricalCoverage> Entries,
    DateOnly? SnapshotAsOfDate)
{
    public static LocalHistoricalCoverageSnapshot Restricted() => new(
        false,
        "历史覆盖摘要未通过本地完整性校验。",
        new Dictionary<string, LocalHistoricalCoverage>(StringComparer.Ordinal),
        null);

    /// <summary>
    /// The signed snapshot's local as-of date. It is coverage metadata only and
    /// never promotes a retained point into a current market quote.
    /// </summary>
    public static LocalHistoricalCoverageSnapshot Verified(
        IReadOnlyDictionary<string, LocalHistoricalCoverage> entries,
        DateOnly? snapshotAsOfDate = null) => new(
        true,
        "历史覆盖已验证为本地基础记录；来源与口径审计尚未完成。",
        entries,
        snapshotAsOfDate);
}

public sealed record LocalHistoricalCoverage(
    string CanonicalId,
    string StartDate,
    string EndDate,
    int PointCount);
