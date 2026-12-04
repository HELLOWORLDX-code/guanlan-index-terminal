using GuanlanDesktop.Models;

namespace GuanlanDesktop.Services;

/// <summary>
/// Builds local search suggestions exclusively from entries that have already passed the snapshot
/// reader's integrity checks. It intentionally exposes identity and category text only.
/// </summary>
public static class VerifiedCatalogSearch
{
    private const int MaximumSuggestions = 12;

    public static string Format(LocalCatalogEntry entry)
    {
        ArgumentNullException.ThrowIfNull(entry);
        return NativeIdentityRestriction.IsRestricted(entry.CanonicalId)
            ? $"{entry.CanonicalId} · {NativeIdentityRestriction.Label}"
            : $"{entry.CanonicalId} · {entry.DisplayName} · {VerifiedCatalogResearchTaxonomy.ResolveCategory(entry)}";
    }

    public static IReadOnlyList<string> Suggest(IEnumerable<LocalCatalogEntry> verifiedEntries, string? query)
    {
        ArgumentNullException.ThrowIfNull(verifiedEntries);

        var normalizedQuery = query?.Trim();
        if (string.IsNullOrWhiteSpace(normalizedQuery))
        {
            return [];
        }

        return verifiedEntries
            .Where(entry => MatchesIdentityCategoryOrModelMetric(entry, normalizedQuery))
            .Take(MaximumSuggestions)
            .Select(Format)
            .ToArray();
    }

    /// <summary>
    /// Extends the global search to controlled model vocabulary such as PE, PB, 股息率, PS,
    /// PEG, ROE, 久期 and 信用利差. It searches model applicability only: no metric value,
    /// percentile, source response, or valuation conclusion is exposed.
    /// </summary>
    private static bool MatchesIdentityCategoryOrModelMetric(LocalCatalogEntry entry, string query)
    {
        if (entry.CanonicalId.Contains(query, StringComparison.OrdinalIgnoreCase)
            || entry.DisplayName.Contains(query, StringComparison.CurrentCultureIgnoreCase)
            || VerifiedCatalogResearchTaxonomy.ResolveCategory(entry).Contains(query, StringComparison.CurrentCultureIgnoreCase))
        {
            return true;
        }

        var metricQuery = query.ToUpperInvariant() switch
        {
            "DY" or "DIVIDENDYIELD" or "DIVIDEND YIELD" => "股息率",
            "E/P" or "EP" or "EARNINGSYIELD" or "EARNINGS YIELD" => "收益率",
            _ => query,
        };
        return IndexResearchProfileCatalog.For(entry.CanonicalId, VerifiedCatalogResearchTaxonomy.ResolveCategory(entry))
            .MetricScope.Contains(metricQuery, StringComparison.CurrentCultureIgnoreCase);
    }

    public static IReadOnlyList<LocalCatalogEntry> FilterByCategory(
        IEnumerable<LocalCatalogEntry> verifiedEntries,
        string? category)
        => FilterByCategories(verifiedEntries, sourceCategory: null, researchCategory: category);

    /// <summary>
    /// Intersects the original signed catalog category with the code-owned research taxonomy.
    /// Both selectors are identity-only and are deliberately independent from monitoring data,
    /// market values, source responses, or valuation eligibility.
    /// </summary>
    public static IReadOnlyList<LocalCatalogEntry> FilterByCategories(
        IEnumerable<LocalCatalogEntry> verifiedEntries,
        string? sourceCategory,
        string? researchCategory)
    {
        ArgumentNullException.ThrowIfNull(verifiedEntries);

        var normalizedSourceCategory = sourceCategory?.Trim();
        var normalizedResearchCategory = researchCategory?.Trim();
        return verifiedEntries
            .Where(entry => string.IsNullOrWhiteSpace(normalizedSourceCategory)
                || string.Equals(entry.Category, normalizedSourceCategory, StringComparison.CurrentCulture))
            .Where(entry => string.IsNullOrWhiteSpace(normalizedResearchCategory)
                || string.Equals(VerifiedCatalogResearchTaxonomy.ResolveCategory(entry), normalizedResearchCategory, StringComparison.CurrentCulture))
            .ToArray();
    }

    /// <summary>
    /// Summarizes only verified identity categories and the separately verified retained-history
    /// coverage identifiers.  It intentionally does not read market values, metrics, receipts,
    /// providers, or a runtime database.
    /// </summary>
    public static IReadOnlyList<VerifiedCatalogCategorySummary> SummarizeCategories(
        IEnumerable<LocalCatalogEntry> verifiedEntries,
        IEnumerable<string> historicalCoverageCanonicalIds)
    {
        ArgumentNullException.ThrowIfNull(verifiedEntries);
        ArgumentNullException.ThrowIfNull(historicalCoverageCanonicalIds);

        var coverageIds = historicalCoverageCanonicalIds.ToHashSet(StringComparer.Ordinal);
        return verifiedEntries
            .GroupBy(VerifiedCatalogResearchTaxonomy.ResolveCategory, StringComparer.CurrentCulture)
            .OrderBy(group => group.Key, StringComparer.CurrentCulture)
            .Select(group => new VerifiedCatalogCategorySummary(
                group.Key,
                group.Count(),
                group.Count(entry => coverageIds.Contains(entry.CanonicalId))))
            .ToArray();
    }
}

/// <summary>
/// A compact category projection for native navigation.  The counts are not market data and
/// never represent an update, an eligible valuation, or a recommendation.
/// </summary>
public sealed record VerifiedCatalogCategorySummary(
    string Category,
    int EntryCount,
    int HistoricalCoverageCount);
