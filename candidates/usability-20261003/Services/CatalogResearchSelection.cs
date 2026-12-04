using GuanlanDesktop.Models;

namespace GuanlanDesktop.Services;

// No cached suggestion object is authoritative. Resolve its identity again
// against the current accepted catalogue, including after an async reload.
public static class CatalogResearchSelection
{
    public static LocalCatalogEntry? Resolve(
        LocalCatalogSnapshotResult catalog, IReadOnlyList<LocalCatalogEntry> presentedEntries,
        bool isLoading, string? requestedId, bool allowDefault)
    {
        if (isLoading || !catalog.IsVerifiedRestrictedCatalog
            || catalog.CacheExpiresAt is { } expiry && expiry <= DateTimeOffset.UtcNow
            || requestedId?.Contains("930903", StringComparison.Ordinal) == true) return null;
        var current = presentedEntries.Where(entry =>
            catalog.Entries.Any(identity => identity.CanonicalId == entry.CanonicalId)).ToArray();
        var selected = current.FirstOrDefault(entry => entry.CanonicalId == requestedId);
        if (selected is not null || !allowDefault) return selected;
        return current.FirstOrDefault(entry => entry.CanonicalId == "000300")
            ?? current.FirstOrDefault(entry =>
                !entry.CanonicalId.Contains("930903", StringComparison.Ordinal)
                && !NativeIdentityRestriction.IsRestricted(entry.CanonicalId));
    }
}
