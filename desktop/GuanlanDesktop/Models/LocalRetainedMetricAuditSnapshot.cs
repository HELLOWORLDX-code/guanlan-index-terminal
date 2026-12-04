namespace GuanlanDesktop.Models;

/// <summary>
/// A hash-verified, value-free audit of retained metric rows.  It records why
/// a retained field is still restricted; it is never a valuation input.
/// </summary>
public sealed record LocalRetainedMetricAuditSnapshot(
    bool IsVerified,
    string StatusText,
    IReadOnlyDictionary<string, IReadOnlyList<LocalRetainedMetricAuditEntry>> EntriesByCanonicalId)
{
    public static LocalRetainedMetricAuditSnapshot Restricted() => new(
        false,
        "保留指标字段审计摘要未通过本地完整性校验。",
        new Dictionary<string, IReadOnlyList<LocalRetainedMetricAuditEntry>>(StringComparer.Ordinal));

    public static LocalRetainedMetricAuditSnapshot Verified(
        IReadOnlyDictionary<string, IReadOnlyList<LocalRetainedMetricAuditEntry>> entries) => new(
        true,
        $"已载入 {entries.Values.Sum(items => items.Count):N0} 项保留字段审计；全部保持受限，不构成正式估值输入。",
        entries);
}

/// <summary>
/// Controlled diagnostic metadata only.  No metric values, raw response,
/// provider URL, token, score, percentile or investment conclusion is stored.
/// </summary>
public sealed record LocalRetainedMetricAuditEntry(
    string CanonicalId,
    string FieldName,
    string StartDate,
    string EndDate,
    int RecordCount,
    string DefinitionShape,
    string UnitState,
    string PriceVariantState,
    string LatestReceiptState,
    IReadOnlyList<string> BlockingGates);
