using GuanlanDesktop.Models;

namespace GuanlanDesktop.Services;

/// <summary>
/// Identity-only UI facets, deliberately independent of model-routing categories.
/// Input entries must already come from the verified catalogue. A label or priority
/// is not a source licence, constituent classification, data-availability claim or
/// permission to evaluate. Exact IDs retain every market suffix and legacy alias.
/// </summary>
public static class CatalogBrowseTaxonomy
{
    // The signed catalogue proves local membership, not official identity correctness.
    // Only the six public-name/code concordances in this release are tagged.
    // All other newly proposed tags are withheld pending identity review.
    // No display-name inference, suffix conversion or quarantine override.
    private static readonly IReadOnlyDictionary<string, string> SectorById =
        new Dictionary<string, string>(StringComparer.Ordinal)
        {
            ["399971"] = "传媒",
            ["399986SZ"] = "银行",
            ["000933SH"] = "医药生物",
            ["399989SZ"] = "医药生物",
            ["931079CSI"] = "通信",
            ["399967SZ"] = "军工",
        };

    // Editorial browsing order only. It must not drive providers, schedules,
    // ownership, request budgets, model selection or formal-valuation admission.
    private static readonly string[] CoreIds =
    [
        "000001SH",
        "000016SH",
        "000300",
        "000905",
        "000852SH",
        "932000CSI",
        "930050CSI",
        "000510SH",
        "399006SZ",
        "000688SH",
        "000922",
        "H30269",
        "399986SZ",
        "000933SH",
        "399989SZ",
        "931079CSI",
        "399971",
        "399967SZ",
    ];

    private static readonly IReadOnlyDictionary<string, int> PriorityById =
        CoreIds.Select((id, position) => (id, position))
            .ToDictionary(item => item.id, item => item.position, StringComparer.Ordinal);

    public static string Sector(LocalCatalogEntry entry)
    {
        ArgumentNullException.ThrowIfNull(entry);
        return SectorById.TryGetValue(entry.CanonicalId, out var sector) ? sector : string.Empty;
    }

    public static string Type(LocalCatalogEntry entry)
    {
        ArgumentNullException.ThrowIfNull(entry);
        // Reviewed browse-only exceptions; do not mutate the signed category or
        // research/model routing. Exact matching never admits suffix/name aliases.
        if (entry.CanonicalId is "399006SZ" or "000688SH")
            return "宽基";
        // Other identities retain the signed-category display mapping.
        return entry.Category switch
        {
            "宽基指数" => "宽基",
            "行业指数" => "行业",
            "成长指数" or "主题指数" or "成长与主题" => "主题",
            "价值与策略" or "红利价值" => "策略",
            _ => "其他",
        };
    }

    public static IReadOnlyList<LocalCatalogEntry> Filter(
        IEnumerable<LocalCatalogEntry> entries, string? type, string? sector)
    {
        ArgumentNullException.ThrowIfNull(entries);
        var chosenType = type?.Trim();
        var chosenSector = sector?.Trim();
        // Filtering preserves original records and their order, never aliases IDs.
        return entries
            .Where(entry => string.IsNullOrEmpty(chosenType)
                || string.Equals(Type(entry), chosenType, StringComparison.Ordinal))
            .Where(entry => string.IsNullOrEmpty(chosenSector)
                || string.Equals(Sector(entry), chosenSector, StringComparison.Ordinal))
            .ToArray();
    }

    public static IReadOnlyList<CatalogBrowseSector> Sectors(IEnumerable<LocalCatalogEntry> entries)
    {
        ArgumentNullException.ThrowIfNull(entries);
        return entries
            .Select(Sector)
            .Where(sector => sector.Length > 0)
            .GroupBy(sector => sector, StringComparer.Ordinal)
            .OrderBy(group => group.Key, StringComparer.Ordinal)
            .Select(group => new CatalogBrowseSector(group.Key, group.Count()))
            .ToArray();
    }

    public static int Priority(LocalCatalogEntry entry)
    {
        ArgumentNullException.ThrowIfNull(entry);
        return PriorityById.TryGetValue(entry.CanonicalId, out var position) ? position : int.MaxValue;
    }
}

/// <summary>Counts identity rows in the caller's verified subset, not usable data.</summary>
public sealed record CatalogBrowseSector(string Sector, int Count);
