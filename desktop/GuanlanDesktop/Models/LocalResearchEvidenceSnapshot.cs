namespace GuanlanDesktop.Models;

/// <summary>
/// A narrow, authenticated local projection for product-mapping and constituent
/// coverage. Product evidence stays count-only. Constituent search exposes
/// only the reviewed local stock identity, industry, index identity and
/// evidence date; prices, weights, sources, URLs and credentials stay outside
/// this surface.
/// </summary>
public sealed record LocalResearchEvidenceSnapshot(
    LocalResearchEvidenceState State,
    string StatusText,
    IReadOnlyDictionary<string, LocalProductMappingCoverage> ProductMappings,
    IReadOnlyDictionary<string, LocalConstituentCoverage> Constituents,
    IReadOnlyList<LocalConstituentSearchEntry> ConstituentSearchEntries)
{
    public bool IsVerified => State == LocalResearchEvidenceState.Verified;

    public static LocalResearchEvidenceSnapshot Unavailable() => new(
        LocalResearchEvidenceState.Unavailable,
        "本机产品与成分数据尚未生成经完整性校验的摘要。",
        new Dictionary<string, LocalProductMappingCoverage>(StringComparer.Ordinal),
        new Dictionary<string, LocalConstituentCoverage>(StringComparer.Ordinal),
        []);

    public static LocalResearchEvidenceSnapshot Restricted() => new(
        LocalResearchEvidenceState.Restricted,
        "本机产品与成分数据未通过完整性、身份或日期校验。",
        new Dictionary<string, LocalProductMappingCoverage>(StringComparer.Ordinal),
        new Dictionary<string, LocalConstituentCoverage>(StringComparer.Ordinal),
        []);

    public static LocalResearchEvidenceSnapshot Verified(
        IReadOnlyDictionary<string, LocalProductMappingCoverage> productMappings,
        IReadOnlyDictionary<string, LocalConstituentCoverage> constituents,
        IReadOnlyList<LocalConstituentSearchEntry> constituentSearchEntries) => new(
        LocalResearchEvidenceState.Verified,
        "本机产品与成分摘要已校验；个股检索仅限已核验成分身份，不构成产品推荐或正式估值。",
        productMappings,
        constituents,
        constituentSearchEntries);
}

public enum LocalResearchEvidenceState
{
    Unavailable,
    Restricted,
    Verified,
}

public sealed record LocalProductMappingCoverage(
    string CanonicalId,
    string AsOfDate,
    int EtfCount,
    int OffExchangeFundCount);

public sealed record LocalConstituentCoverage(
    string CanonicalId,
    string AsOfDate,
    int ConstituentCount,
    int IndustryCount);

/// <summary>
/// A reviewed local constituent identity that may appear in global search.
/// This is intentionally not a market-data, weight, score or recommendation
/// record.
/// </summary>
public sealed record LocalConstituentSearchEntry(
    string CanonicalId,
    string AsOfDate,
    string StockCode,
    string StockName,
    string Industry);
