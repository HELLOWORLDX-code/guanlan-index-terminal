namespace GuanlanDesktop.Models;

/// <summary>
/// A hash-verified, value-free summary of retained basic metric coverage.
/// It never contains PE/PB values, rankings, valuation scores, or advice.
/// </summary>
public sealed record LocalMetricCoverageSnapshot(
    bool IsVerified,
    string StatusText,
    IReadOnlyDictionary<string, LocalMetricCoverage> Entries)
{
    public static LocalMetricCoverageSnapshot Restricted() => new(
        false,
        "基础指标覆盖摘要未通过本地完整性校验。",
        new Dictionary<string, LocalMetricCoverage>(StringComparer.Ordinal));

    public static LocalMetricCoverageSnapshot Verified(IReadOnlyDictionary<string, LocalMetricCoverage> entries) => new(
        true,
        entries.Values.All(entry => entry.HasVerifiedDefinitionEvidence)
            ? "基础指标覆盖、定义、单位、PR/TR 与来源回执已通过本地校验；正式估值仍需独立门禁。"
            : "基础指标覆盖仅保留字段名；定义、单位、PR/TR 与来源回执未校验，不构成自动评估输入。",
        entries);
}

/// <summary>
/// A value-free coverage entry. Field evidence is deliberately per identity:
/// a verified PE/PB definition for one index never qualifies another index's
/// dividend, commodity or fixed-income assessment route.
/// </summary>
public sealed record LocalMetricCoverage(
    string CanonicalId,
    string StartDate,
    string EndDate,
    IReadOnlyList<string> FieldNames,
    int RecordCount,
    bool HasVerifiedDefinitionEvidence = false)
{
    /// <summary>
    /// Per-field, value-free definition evidence retained from a strict v2
    /// coverage envelope. The planner uses it to distinguish a required
    /// DY_TTM or PS_TTM definition from an arbitrary same-named field.
    /// </summary>
    public IReadOnlyDictionary<string, LocalMetricFieldEvidence> FieldEvidenceByName { get; init; } =
        new Dictionary<string, LocalMetricFieldEvidence>(StringComparer.Ordinal);

    /// <summary>
    /// Value-free, per-field historical coverage. Runtime v2 projections use
    /// this to tell the detail page how many dated observations exist for PE,
    /// PB and other model fields without leaking a value or treating the
    /// retained cache as audited valuation history.
    /// </summary>
    public IReadOnlyDictionary<string, LocalMetricFieldCoverage> FieldCoverageByName { get; init; } =
        new Dictionary<string, LocalMetricFieldCoverage>(StringComparer.Ordinal);
}

/// <summary>
/// Count-and-date metadata for one retained field only. It deliberately has no
/// value, source payload, percentile, score or valuation conclusion.
/// </summary>
public sealed record LocalMetricFieldCoverage(
    string FieldName,
    string StartDate,
    string EndDate,
    int RecordCount);

/// <summary>
/// Definition metadata only. It deliberately retains no metric value,
/// percentile, source URL, raw response, or credential.
/// </summary>
public sealed record LocalMetricFieldEvidence(
    string FieldName,
    string DefinitionId,
    string Unit,
    string PriceVariant,
    string SourceTier,
    string SourceReceiptDigest,
    string ObservedDate);
