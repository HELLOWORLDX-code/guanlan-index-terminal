namespace GuanlanDesktop.Models;

/// <summary>
/// Value-free state for one reviewed-research requirement of a selected index.
/// It deliberately carries no product name, fee, assets, constituent weight,
/// source URL, score or investment conclusion.
/// </summary>
public sealed record ResearchEvidenceRequirementRow(
    string Requirement,
    string StatusText,
    string DetailText)
{
    public string AccessibleName => $"资料要求：{Requirement}；状态：{StatusText}；{DetailText}";
}

/// <summary>
/// Bounded result for the product and constituent evidence matrix. This is a
/// separate layer from model fields, price monitoring, and formal valuation.
/// </summary>
public sealed record ResearchEvidenceRequirementMatrixResult(
    string SummaryText,
    IReadOnlyList<ResearchEvidenceRequirementRow> Rows);
