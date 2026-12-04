using System.Globalization;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using GuanlanDesktop.Models;

namespace GuanlanDesktop.Services;

/// <summary>
/// Reads an application-shipped, bounded history cache for the verified local
/// catalogue. The desktop never opens SQLite, a provider response, a worker,
/// or a credential. Every series must remain one-to-one with a caller-supplied
/// verified identity; source-code collisions are excluded by the exporter.
/// </summary>
public sealed class LocalCatalogHistoricalPriceSnapshotReader
{
    private const string AnchorRelativePath = "Configuration\\local-catalog-history-trust-anchor.json";
    private const string DirectoryRelativePath = "Configuration\\catalog_history_snapshot";
    private const string AnchorSchema = "guanlan.desktop-catalog-history-trust-anchor.v1";
    private const string ManifestSchema = "guanlan.desktop-catalog-history-manifest.v1";
    private const string SnapshotSchema = "guanlan.desktop-catalog-history-snapshot.v1";
    private const string ManifestFile = "catalog-history-manifest.json";
    private const string SnapshotFile = "catalog-history.snapshot.json";
    private const int MaximumSnapshotBytes = 4 * 1024 * 1024;
    private const int MaximumSeriesCount = 299;
    private const int MaximumPointsPerSeries = 240;
    private static readonly Regex DatePattern = new("^[0-9]{8}$", RegexOptions.Compiled | RegexOptions.CultureInvariant);
    private static readonly TimeZoneInfo ChinaStandardTime = TimeZoneInfo.FindSystemTimeZoneById("China Standard Time");

    public LocalHistoricalPriceSnapshot ReadConfiguredSnapshot(IReadOnlySet<string> allowedIds) => Read(
        Path.Combine(AppContext.BaseDirectory, DirectoryRelativePath),
        Path.Combine(AppContext.BaseDirectory, AnchorRelativePath),
        allowedIds);

    public LocalHistoricalPriceSnapshot Read(string directoryPath, string anchorPath, IReadOnlySet<string> allowedIds)
    {
        if (allowedIds.Count is 0 or > MaximumSeriesCount || allowedIds.Any(IsProhibited))
        {
            return LocalHistoricalPriceSnapshot.Restricted();
        }

        try
        {
            var directory = Path.GetFullPath(directoryPath);
            if (!Directory.Exists(directory) || HasReparsePoint(directory)) return LocalHistoricalPriceSnapshot.Restricted();
            var anchor = ReadBytes(anchorPath, 64 * 1024);
            if (anchor is null) return LocalHistoricalPriceSnapshot.Restricted();
            using var anchorJson = JsonDocument.Parse(WithoutBom(anchor));
            if (!ExactKeys(anchorJson.RootElement, "schema", "manifestSha256")
                || !Exact(anchorJson.RootElement, "schema", AnchorSchema)
                || !StringValue(anchorJson.RootElement, "manifestSha256", out var manifestHash)
                || !Sha(manifestHash)) return LocalHistoricalPriceSnapshot.Restricted();
            var manifest = ReadBytes(Path.Combine(directory, ManifestFile), 64 * 1024);
            if (manifest is null || !Matches(manifest, manifestHash)) return LocalHistoricalPriceSnapshot.Restricted();
            using var manifestJson = JsonDocument.Parse(WithoutBom(manifest));
            var root = manifestJson.RootElement;
            if (!ExactKeys(root, "schema", "snapshotFile", "snapshotSha256", "createdAt", "expiresAt", "seriesCount", "retainedPointCount", "sampledPointCount")
                || !Exact(root, "schema", ManifestSchema)
                || !StringValue(root, "snapshotFile", out var file) || file != SnapshotFile
                || !StringValue(root, "snapshotSha256", out var snapshotHash) || !Sha(snapshotHash)
                || !StringValue(root, "createdAt", out var created) || !StringValue(root, "expiresAt", out var expires)
                || !DateTimeOffset.TryParse(created, CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out var createdAt)
                || !DateTimeOffset.TryParse(expires, CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out var expiresAt)
                || createdAt > DateTimeOffset.UtcNow.AddMinutes(5) || createdAt >= expiresAt || expiresAt <= DateTimeOffset.UtcNow
                || !Int(root, "seriesCount", out var seriesCount) || seriesCount is < 1 or > MaximumSeriesCount || seriesCount > allowedIds.Count
                || !Int(root, "retainedPointCount", out var retainedCount) || retainedCount < seriesCount
                || !Int(root, "sampledPointCount", out var sampledCount) || sampledCount < seriesCount || sampledCount > seriesCount * MaximumPointsPerSeries)
            {
                return LocalHistoricalPriceSnapshot.Restricted();
            }
            var snapshot = ReadBytes(Path.Combine(directory, file), MaximumSnapshotBytes);
            if (snapshot is null || !Matches(snapshot, snapshotHash)) return LocalHistoricalPriceSnapshot.Restricted();
            return ParseSnapshot(snapshot, allowedIds, seriesCount, retainedCount, sampledCount);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException or ArgumentException or FormatException)
        {
            return LocalHistoricalPriceSnapshot.Restricted();
        }
    }

    private static LocalHistoricalPriceSnapshot ParseSnapshot(byte[] bytes, IReadOnlySet<string> allowedIds, int expectedSeries, int expectedRetained, int expectedSampled)
    {
        using var document = JsonDocument.Parse(WithoutBom(bytes));
        var root = document.RootElement;
        if (!ExactKeys(root, "schema", "series") || !Exact(root, "schema", SnapshotSchema)
            || !root.TryGetProperty("series", out var array) || array.ValueKind != JsonValueKind.Array
            || array.GetArrayLength() != expectedSeries) return LocalHistoricalPriceSnapshot.Restricted();
        var series = new Dictionary<string, LocalHistoricalPriceSeries>(StringComparer.Ordinal);
        var retainedTotal = 0;
        var sampledTotal = 0;
        foreach (var item in array.EnumerateArray())
        {
            if (!ExactKeys(item, "canonicalId", "historyState", "startDate", "endDate", "retainedPointCount", "points")
                || !StringValue(item, "canonicalId", out var id) || !allowedIds.Contains(id) || IsProhibited(id)
                || !Exact(item, "historyState", "retained_audit_pending")
                || !StringValue(item, "startDate", out var start) || !ValidHistoricalDate(start)
                || !StringValue(item, "endDate", out var end) || !ValidHistoricalDate(end) || string.CompareOrdinal(start, end) > 0
                || !Int(item, "retainedPointCount", out var retainedPoints) || retainedPoints < 2
                || !item.TryGetProperty("points", out var pointsJson) || pointsJson.ValueKind != JsonValueKind.Array
                || pointsJson.GetArrayLength() is < 2 or > MaximumPointsPerSeries || retainedPoints < pointsJson.GetArrayLength()
                || series.ContainsKey(id)) return LocalHistoricalPriceSnapshot.Restricted();
            var points = new List<LocalHistoricalPricePoint>();
            string previous = string.Empty;
            foreach (var point in pointsJson.EnumerateArray())
            {
                if (!ExactKeys(point, "date", "close") || !StringValue(point, "date", out var date)
                    || !ValidHistoricalDate(date) || string.CompareOrdinal(date, previous) <= 0
                    || !point.TryGetProperty("close", out var closeValue) || !closeValue.TryGetDouble(out var close)
                    || !double.IsFinite(close) || close <= 0) return LocalHistoricalPriceSnapshot.Restricted();
                previous = date;
                points.Add(new LocalHistoricalPricePoint(date, close));
            }
            if (points[0].Date != start || points[^1].Date != end) return LocalHistoricalPriceSnapshot.Restricted();
            retainedTotal += retainedPoints;
            sampledTotal += points.Count;
            series.Add(id, new LocalHistoricalPriceSeries(id, start, end, points, retainedPoints));
        }
        return series.Count == expectedSeries && retainedTotal == expectedRetained && sampledTotal == expectedSampled
            ? LocalHistoricalPriceSnapshot.Verified(series)
            : LocalHistoricalPriceSnapshot.Restricted();
    }

    private static bool IsProhibited(string id) => id.Contains("930903", StringComparison.Ordinal);
    private static byte[]? ReadBytes(string path, int maximumBytes)
    {
        try
        {
            if (!File.Exists(path) || HasReparsePoint(Path.GetFullPath(path))) return null;
            using var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read, 4096, FileOptions.SequentialScan);
            if (stream.Length <= 0 || stream.Length > maximumBytes) return null;
            var bytes = GC.AllocateUninitializedArray<byte>((int)stream.Length);
            var read = 0;
            while (read < bytes.Length) { var count = stream.Read(bytes, read, bytes.Length - read); if (count == 0) return null; read += count; }
            return stream.ReadByte() == -1 ? bytes : null;
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or ArgumentException) { return null; }
    }
    private static bool HasReparsePoint(string path) { for (var current = path; ; current = Directory.GetParent(current)?.FullName ?? string.Empty) { if ((File.GetAttributes(current) & FileAttributes.ReparsePoint) != 0) return true; if (Directory.GetParent(current) is null) return false; } }
    private static ReadOnlyMemory<byte> WithoutBom(byte[] bytes) => bytes.Length >= 3 && bytes[0] == 0xEF && bytes[1] == 0xBB && bytes[2] == 0xBF ? bytes.AsMemory(3) : bytes;
    private static bool Matches(byte[] bytes, string expected) => CryptographicOperations.FixedTimeEquals(Encoding.ASCII.GetBytes(Convert.ToHexString(SHA256.HashData(bytes))), Encoding.ASCII.GetBytes(expected));
    private static bool Sha(string value) => value.Length == 64 && value.All(character => character is >= '0' and <= '9' or >= 'A' and <= 'F' or >= 'a' and <= 'f');
    private static bool Exact(JsonElement element, string name, string expected) => StringValue(element, name, out var value) && value == expected;
    private static bool Int(JsonElement element, string name, out int value)
    {
        value = 0;
        return element.TryGetProperty(name, out var property) && property.TryGetInt32(out value);
    }
    private static bool ExactKeys(JsonElement element, params string[] expected) => element.ValueKind == JsonValueKind.Object && element.EnumerateObject().Select(property => property.Name).OrderBy(name => name, StringComparer.Ordinal).SequenceEqual(expected.OrderBy(name => name, StringComparer.Ordinal), StringComparer.Ordinal);
    private static bool StringValue(JsonElement element, string name, out string value) { value = string.Empty; return element.TryGetProperty(name, out var property) && property.ValueKind == JsonValueKind.String && (value = property.GetString() ?? string.Empty) is not null; }
    private static bool ValidDate(string value) { if (!DatePattern.IsMatch(value)) return false; try { _ = DateTime.ParseExact(value, "yyyyMMdd", CultureInfo.InvariantCulture); return true; } catch (FormatException) { return false; } }
    private static bool ValidHistoricalDate(string value) => ValidDate(value) && DateOnly.ParseExact(value, "yyyyMMdd", CultureInfo.InvariantCulture) <= DateOnly.FromDateTime(TimeZoneInfo.ConvertTime(DateTimeOffset.UtcNow, ChinaStandardTime).Date);
}
