using GuanlanDesktop.Models;

namespace GuanlanDesktop.Services;

/// <summary>
/// Builds bounded, local-only suggestions for the terminal search box.
/// Index, category and model-metric suggestions are sourced from the signed
/// catalogue. Stock suggestions are sourced only from the authenticated local
/// constituent envelope; no database, provider, credential or market value is
/// accessed by this service.
/// </summary>
public static class GlobalResearchSearch
{
    private const int MaximumSuggestions = 12;

    public static IReadOnlyList<GlobalResearchSearchResult> Suggest(
        IReadOnlyList<LocalCatalogEntry> verifiedEntries,
        LocalResearchEvidenceSnapshot researchEvidence,
        string? query)
    {
        ArgumentNullException.ThrowIfNull(verifiedEntries);
        ArgumentNullException.ThrowIfNull(researchEvidence);

        var normalized = query?.Trim() ?? string.Empty;
        if (normalized.Length == 0)
        {
            return [];
        }

        var results = new List<GlobalResearchSearchResult>();
        foreach (var text in VerifiedCatalogSearch.Suggest(verifiedEntries, normalized))
        {
            var index = verifiedEntries.FirstOrDefault(entry =>
                string.Equals(VerifiedCatalogSearch.Format(entry), text, StringComparison.Ordinal));
            if (index is not null)
            {
                results.Add(GlobalResearchSearchResult.ForIndex(text, index));
            }
        }

        if (researchEvidence.IsVerified)
        {
            foreach (var constituent in researchEvidence.ConstituentSearchEntries
                         .Where(entry => entry.StockCode.Contains(normalized, StringComparison.OrdinalIgnoreCase)
                             || entry.StockName.Contains(normalized, StringComparison.CurrentCultureIgnoreCase)
                             || entry.Industry.Contains(normalized, StringComparison.CurrentCultureIgnoreCase))
                         .Take(MaximumSuggestions))
            {
                results.Add(GlobalResearchSearchResult.ForConstituent(constituent));
            }
        }

        if (results.Count == 0 && IsLikelyStockCode(normalized))
        {
            results.Add(GlobalResearchSearchResult.RestrictedStock(normalized));
        }

        return results.Take(MaximumSuggestions).ToArray();
    }

    private static bool IsLikelyStockCode(string query) =>
        query.Length == 6 && query.All(char.IsDigit);
}

/// <summary>
/// A fixed-shape search result. The display text contains no source artifact,
/// price, weight, valuation, score or recommendation.
/// </summary>
public sealed record GlobalResearchSearchResult(
    GlobalResearchSearchResultKind Kind,
    string DisplayText,
    LocalCatalogEntry? IndexEntry,
    LocalConstituentSearchEntry? Constituent)
{
    public static GlobalResearchSearchResult ForIndex(string displayText, LocalCatalogEntry entry) =>
        new(GlobalResearchSearchResultKind.Index, displayText, entry, null);

    public static GlobalResearchSearchResult ForConstituent(LocalConstituentSearchEntry entry) =>
        new(
            GlobalResearchSearchResultKind.Constituent,
            $"股票 · {entry.StockCode} · {entry.StockName} · {entry.Industry} · 成分资料 {entry.AsOfDate}",
            null,
            entry);

    public static GlobalResearchSearchResult RestrictedStock(string stockCode) =>
        new(
            GlobalResearchSearchResultKind.RestrictedStock,
            $"股票 · {stockCode} · 成分资料尚未导入或未通过本机校验",
            null,
            null);

    public override string ToString() => DisplayText;
}

public enum GlobalResearchSearchResultKind
{
    Index,
    Constituent,
    RestrictedStock,
}
