using System.Security.Cryptography;
using System.Text.Json;

namespace GuanlanDesktop.Services;

/// <summary>A cheap change signal only; the existing readers still validate all data.</summary>
public static class RetainedHistorySnapshotVersion
{
    public static string ReadConfigured() => Read(Path.Combine(AppContext.BaseDirectory, "Configuration"));

    public static string Read(string configuration, DateTimeOffset? now = null)
    {
        try
        {
            var hashes = new List<string>();
            foreach (var name in new[] { "local-catalog-history-trust-anchor.json", "local-history-coverage-trust-anchor.json" })
            {
                var path = Path.Combine(configuration, name);
                var info = new FileInfo(path);
                if (!info.Exists || info.Length is < 1 or > 65536 || (info.Attributes & FileAttributes.ReparsePoint) != 0)
                    return "unavailable";
                var bytes = File.ReadAllBytes(path);
                if (bytes.Length is < 1 or > 65536) return "unavailable";
                hashes.Add(Convert.ToHexString(SHA256.HashData(bytes)));
            }
            // Hashes alone do not change when an unchanged cache expires.
            // These dates are only an invalidation signal, not trust decisions.
            foreach (var name in new[] { "catalog_history_snapshot/catalog-history-manifest.json", "history_coverage_snapshot/history-coverage-manifest.json" })
            {
                var info = new FileInfo(Path.Combine(configuration, name));
                if (!info.Exists || info.Length is < 1 or > 65536 || (info.Attributes & FileAttributes.ReparsePoint) != 0)
                    return "unavailable";
                using var document = JsonDocument.Parse(File.ReadAllBytes(info.FullName));
                if (!document.RootElement.TryGetProperty("expiresAt", out var expiry)
                    || !expiry.TryGetDateTimeOffset(out var expiresAt)
                    || expiresAt <= (now ?? DateTimeOffset.UtcNow)) return "unavailable";
            }
            return string.Join(":", hashes);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or ArgumentException or JsonException or InvalidOperationException)
        {
            return "unavailable";
        }
    }
}
