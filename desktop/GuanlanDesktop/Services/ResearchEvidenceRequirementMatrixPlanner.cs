using GuanlanDesktop.Models;

namespace GuanlanDesktop.Services;

/// <summary>
/// Explains the candidate, product-mapping and constituent requirements for
/// one index. Candidate artifacts are a separate, non-review layer. The
/// planner cannot open a formal valuation, infer a recommendation, or reveal
/// a fund or constituent detail that the projections deliberately exclude.
/// </summary>
public static class ResearchEvidenceRequirementMatrixPlanner
{
    public static ResearchEvidenceRequirementMatrixResult Create(
        string canonicalId,
        LocalResearchEvidenceSnapshot snapshot,
        LocalCandidateCollectionStatus? candidateStatus = null)
    {
        ArgumentException.ThrowIfNullOrWhiteSpace(canonicalId);
        ArgumentNullException.ThrowIfNull(snapshot);

        if (IsPermanentlyProhibitedIdentity(canonicalId))
        {
            return new ResearchEvidenceRequirementMatrixResult(
                "资料证据门禁：该身份永久禁配；不接受产品或成分资料，也不进入估值流程。",
                []);
        }

        var candidateRow = CreateCandidateRow(canonicalId, candidateStatus ?? LocalCandidateCollectionStatus.Unavailable());

        if (!snapshot.IsVerified)
        {
            return new ResearchEvidenceRequirementMatrixResult(
                $"资料证据门禁：候选资料为“{candidateRow.StatusText}”；本机产品与成分摘要未通过完整性校验，两项已审核资料均按受限处理，正式估值保持关闭。",
                [
                    candidateRow,
                    new ResearchEvidenceRequirementRow(
                        "代表产品映射",
                        "摘要未校验",
                        "需经审核的场内 ETF 与场外指数基金映射；未校验前不展示产品或推荐。"),
                    new ResearchEvidenceRequirementRow(
                        "成分透视",
                        "摘要未校验",
                        "需同一日期的成分、权重与行业资料；未校验前不展示持仓结构。"),
                ]);
        }

        var productRow = CreateProductRow(canonicalId, snapshot);
        var constituentRow = CreateConstituentRow(canonicalId, snapshot);
        var verifiedCount = new[] { productRow, constituentRow }
            .Count(row => string.Equals(row.StatusText, "摘要已核验", StringComparison.Ordinal));
        return new ResearchEvidenceRequirementMatrixResult(
            $"资料证据门禁：候选资料为“{candidateRow.StatusText}”；已审核资料 {verifiedCount:N0}/2 项。产品映射与成分透视均不替代来源、字段、历史、PIT 和独立验收；正式估值保持关闭。",
            [candidateRow, productRow, constituentRow]);
    }

    private static ResearchEvidenceRequirementRow CreateCandidateRow(
        string canonicalId,
        LocalCandidateCollectionStatus candidateStatus)
    {
        if (!FirstFiveCandidateCanonicalIds.Contains(canonicalId))
        {
            return new ResearchEvidenceRequirementRow(
                "候选资料",
                "不适用",
                "当前候选收集仅允许首批五代表指数；该条目录身份尚未进入候选资料范围。候选资料也不构成已审核证据。");
        }

        return candidateStatus.State switch
        {
            LocalCandidateCollectionState.PartialRestricted => new ResearchEvidenceRequirementRow(
                "候选资料",
                "候选受限",
                "部分候选工件已通过本机完整性校验，但仍有资料接口受限；不能进入产品映射、成分透视或正式估值。"),
            LocalCandidateCollectionState.CompleteCandidateSet => new ResearchEvidenceRequirementRow(
                "候选资料",
                "待人工审核",
                "候选工件已完整收集，仍需核验来源、费用、规模、权重、日期与产品身份后才能形成已审核资料。"),
            LocalCandidateCollectionState.Restricted => new ResearchEvidenceRequirementRow(
                "候选资料",
                "候选受限",
                "候选资料摘要或工件未通过本机完整性校验；不会进入产品映射、成分透视或正式估值。"),
            _ => new ResearchEvidenceRequirementRow(
                "候选资料",
                "尚未收集",
                "尚无通过本机完整性校验的候选工件；产品映射与成分透视仍待经审核来源证据。"),
        };
    }

    private static ResearchEvidenceRequirementRow CreateProductRow(
        string canonicalId,
        LocalResearchEvidenceSnapshot snapshot)
    {
        if (!snapshot.ProductMappings.TryGetValue(canonicalId, out var coverage)
            || coverage.EtfCount < 1
            || coverage.OffExchangeFundCount < 1)
        {
            return new ResearchEvidenceRequirementRow(
                "代表产品映射",
                "尚无覆盖",
                "需经审核的场内 ETF 与场外指数基金映射，并附费用、规模、跟踪方式、成立日期和证据日期；当前不作产品推荐。");
        }

        return new ResearchEvidenceRequirementRow(
            "代表产品映射",
            "摘要已核验",
            $"本机已校验场内 ETF {coverage.EtfCount:N0} 个、场外指数基金 {coverage.OffExchangeFundCount:N0} 个（资料日期 {FormatDate(coverage.AsOfDate)}）；具体产品仍不据此排序或推荐。");
    }

    private static ResearchEvidenceRequirementRow CreateConstituentRow(
        string canonicalId,
        LocalResearchEvidenceSnapshot snapshot)
    {
        if (!snapshot.Constituents.TryGetValue(canonicalId, out var coverage)
            || coverage.ConstituentCount < 1
            || coverage.IndustryCount < 1)
        {
            return new ResearchEvidenceRequirementRow(
                "成分透视",
                "尚无覆盖",
                "需经审核的同日成分、权重和行业资料，并核验权重汇总与身份一致性；当前不展示推测性持仓结构。");
        }

        return new ResearchEvidenceRequirementRow(
            "成分透视",
            "摘要已核验",
            $"本机已校验 {coverage.ConstituentCount:N0} 个成分、{coverage.IndustryCount:N0} 个行业（资料日期 {FormatDate(coverage.AsOfDate)}）；权重明细仍受单独展示门禁约束。");
    }

    private static string FormatDate(string value) => value.Length == 8
        ? $"{value[..4]}-{value[4..6]}-{value[6..]}"
        : "待校验";

    // The verified catalogue retains legacy/provider suffixes (for example
    // 930903CSI). Treat every variant containing the permanent forbidden code
    // as prohibited before it can reach any evidence presentation branch.
    private static bool IsPermanentlyProhibitedIdentity(string canonicalId) =>
        canonicalId.Contains("930903", StringComparison.Ordinal);

    private static readonly IReadOnlySet<string> FirstFiveCandidateCanonicalIds =
        new HashSet<string>(StringComparer.Ordinal)
        {
            "000300", "000905", "000922", "H30269", "399971",
        };
}
