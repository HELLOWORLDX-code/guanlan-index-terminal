namespace GuanlanDesktop.Models;

/// <summary>
/// A deliberately narrow, local-only description of a research-candidate
/// collection. Candidate artifacts are not reviewed product or constituent
/// evidence and cannot enable any valuation surface.
/// </summary>
public sealed record LocalCandidateCollectionStatus(
    LocalCandidateCollectionState State,
    string StatusText,
    int ArtifactCount,
    string AsOfDate)
{
    public static LocalCandidateCollectionStatus Unavailable() => new(
        LocalCandidateCollectionState.Unavailable,
        "候选资料尚未生成；产品与成分仍待经审阅来源证据。",
        0,
        string.Empty);

    public static LocalCandidateCollectionStatus Restricted() => new(
        LocalCandidateCollectionState.Restricted,
        "候选资料摘要或工件未通过本机完整性校验；不会进入产品映射、成分透视或正式估值。",
        0,
        string.Empty);

    public static LocalCandidateCollectionStatus PartialRestricted(int artifactCount, string asOfDate, string restrictionLabel) => new(
        LocalCandidateCollectionState.PartialRestricted,
        $"候选资料：本机完整性已核验 {artifactCount:N0} 份候选工件（资料日期 {FormatDate(asOfDate)}）；{restrictionLabel}。该缓存未进入产品映射、成分透视或正式估值。",
        artifactCount,
        asOfDate);

    public static LocalCandidateCollectionStatus CompleteCandidateSet(int artifactCount, string asOfDate) => new(
        LocalCandidateCollectionState.CompleteCandidateSet,
        $"候选资料：本机完整性已核验 {artifactCount:N0} 份候选工件（资料日期 {FormatDate(asOfDate)}）；仍待来源、费用、规模、权重与日期的审阅证据，未进入正式估值。",
        artifactCount,
        asOfDate);

    private static string FormatDate(string value) =>
        value.Length == 8 ? $"{value[..4]}-{value[4..6]}-{value[6..]}" : "待校验";
}

public enum LocalCandidateCollectionState
{
    Unavailable,
    Restricted,
    PartialRestricted,
    CompleteCandidateSet,
}
