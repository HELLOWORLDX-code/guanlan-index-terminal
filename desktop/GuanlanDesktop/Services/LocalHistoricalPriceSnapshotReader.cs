using System.Globalization;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using GuanlanDesktop.Models;

namespace GuanlanDesktop.Services;

/// <summary>
/// Reads only the application-shipped first-five historical snapshot. This reader never opens the
/// SQLite database, starts a worker, enumerates a data directory, reads credentials, or uses a network.
/// </summary>
public sealed class LocalHistoricalPriceSnapshotReader
{
    private const string AnchorRelativePath = "Configuration\\local-first5-history-trust-anchor.json";
    private const string DirectoryRelativePath = "Configuration\\first5_history_snapshot";
    private const string AnchorSchema = "guanlan.desktop-first5-history-trust-anchor.v1";
    private const string ManifestSchema = "guanlan.desktop-first5-history-manifest.v1";
    private const string SnapshotSchema = "guanlan.desktop-first5-history-snapshot.v1";
    private const string ManifestFile = "first5-history-manifest.json";
    private const int MaximumSnapshotBytes = 2 * 1024 * 1024;
    private static readonly HashSet<string> AllowedIds = new(StringComparer.Ordinal)
    { "000300", "000905", "000922", "H30269", "399971" };
    private static readonly Regex DatePattern = new("^[0-9]{8}$", RegexOptions.Compiled | RegexOptions.CultureInvariant);
    private static readonly TimeZoneInfo ChinaStandardTime = TimeZoneInfo.FindSystemTimeZoneById("China Standard Time");

    public LocalHistoricalPriceSnapshot ReadConfiguredSnapshot() => Read(
        Path.Combine(AppContext.BaseDirectory, DirectoryRelativePath),
        Path.Combine(AppContext.BaseDirectory, AnchorRelativePath));

    public LocalHistoricalPriceSnapshot Read(string directoryPath, string anchorPath)
    {
        try
        {
            var directory = Path.GetFullPath(directoryPath);
            if (!Directory.Exists(directory) || HasReparsePoint(directory)) return LocalHistoricalPriceSnapshot.Restricted();
            var anchor = ReadBytes(anchorPath, 64 * 1024);
            if (anchor is null) return LocalHistoricalPriceSnapshot.Restricted();
            using var anchorJson = JsonDocument.Parse(WithoutBom(anchor));
            if (!ExactKeys(anchorJson.RootElement, "schema", "manifestSha256") || !Exact(anchorJson.RootElement, "schema", AnchorSchema) || !StringValue(anchorJson.RootElement, "manifestSha256", out var manifestHash) || !Sha(manifestHash)) return LocalHistoricalPriceSnapshot.Restricted();
            var manifest = ReadBytes(Path.Combine(directory, ManifestFile), 64 * 1024);
            if (manifest is null || !Matches(manifest, manifestHash)) return LocalHistoricalPriceSnapshot.Restricted();
            using var manifestJson = JsonDocument.Parse(WithoutBom(manifest));
            var root = manifestJson.RootElement;
            if (!ExactKeys(root, "schema", "snapshotFile", "snapshotSha256", "createdAt", "expiresAt", "seriesCount") || !Exact(root, "schema", ManifestSchema) || !StringValue(root, "snapshotFile", out var file) || file != "first5-history.snapshot.json" || !StringValue(root, "snapshotSha256", out var snapshotHash) || !Sha(snapshotHash) || !StringValue(root, "createdAt", out var created) || !StringValue(root, "expiresAt", out var expires) || !DateTimeOffset.TryParse(created, CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out var createdAt) || !DateTimeOffset.TryParse(expires, CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out var expiresAt) || createdAt > DateTimeOffset.UtcNow.AddMinutes(5) || createdAt >= expiresAt || expiresAt <= DateTimeOffset.UtcNow || !root.TryGetProperty("seriesCount", out var count) || !count.TryGetInt32(out var seriesCount) || seriesCount != 5) return LocalHistoricalPriceSnapshot.Restricted();
            var snapshot = ReadBytes(Path.Combine(directory, file), MaximumSnapshotBytes);
            if (snapshot is null || !Matches(snapshot, snapshotHash)) return LocalHistoricalPriceSnapshot.Restricted();
            return ParseSnapshot(snapshot);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException or ArgumentException or FormatException)
        {
            return LocalHistoricalPriceSnapshot.Restricted();
        }
    }

    private static LocalHistoricalPriceSnapshot ParseSnapshot(byte[] bytes)
    {
        using var document = JsonDocument.Parse(WithoutBom(bytes));
        var root = document.RootElement;
        if (!ExactKeys(root, "schema", "series") || !Exact(root, "schema", SnapshotSchema) || !root.TryGetProperty("series", out var array) || array.ValueKind != JsonValueKind.Array || array.GetArrayLength() != 5) return LocalHistoricalPriceSnapshot.Restricted();
        var series = new Dictionary<string, LocalHistoricalPriceSeries>(StringComparer.Ordinal);
        foreach (var item in array.EnumerateArray())
        {
            if (!ExactKeys(item, "canonicalId", "historyState", "startDate", "endDate", "points") || !StringValue(item, "canonicalId", out var id)
                || !StringValue(item, "startDate", out var start)
                || !StringValue(item, "endDate", out var end)
                || !item.TryGetProperty("points", out var pointsJson)) return LocalHistoricalPriceSnapshot.Restricted();
            if (!AllowedIds.Contains(id)
                || !Exact(item, "historyState", "retained_audit_pending")
                || !ValidHistoricalDate(start)
                || !ValidHistoricalDate(end)
                || string.CompareOrdinal(start, end) > 0
                || pointsJson.ValueKind != JsonValueKind.Array
                || pointsJson.GetArrayLength() is < 2 or > 7000
                || series.ContainsKey(id)) return LocalHistoricalPriceSnapshot.Restricted();
            var points = new List<LocalHistoricalPricePoint>(); string previous = string.Empty;
            foreach (var point in pointsJson.EnumerateArray())
            {
                if (!ExactKeys(point, "date", "close") || !StringValue(point, "date", out var date) || !point.TryGetProperty("close", out var closeValue)) return LocalHistoricalPriceSnapshot.Restricted();
                if (!ValidHistoricalDate(date) || string.CompareOrdinal(date, previous) <= 0 || !closeValue.TryGetDouble(out var close) || !double.IsFinite(close) || close <= 0) return LocalHistoricalPriceSnapshot.Restricted();
                previous = date; points.Add(new LocalHistoricalPricePoint(date, close));
            }
            if (points[0].Date != start || points[^1].Date != end) return LocalHistoricalPriceSnapshot.Restricted();
            series.Add(id, new LocalHistoricalPriceSeries(id, start, end, points, points.Count));
        }
        return series.Count == 5 ? LocalHistoricalPriceSnapshot.Verified(series) : LocalHistoricalPriceSnapshot.Restricted();
    }

    private static byte[]? ReadBytes(string path, int max)
    {
        try { if (!File.Exists(path) || HasReparsePoint(Path.GetFullPath(path))) return null; using var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read, 4096, FileOptions.SequentialScan); if (stream.Length <= 0 || stream.Length > max) return null; var bytes = GC.AllocateUninitializedArray<byte>((int)stream.Length); var read = 0; while (read < bytes.Length) { var n = stream.Read(bytes, read, bytes.Length-read); if (n == 0) return null; read += n; } return stream.ReadByte() == -1 ? bytes : null; } catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or ArgumentException) { return null; }
    }
    private static bool HasReparsePoint(string path) { for (var current = path; ; current = Directory.GetParent(current)?.FullName ?? string.Empty) { if ((File.GetAttributes(current) & FileAttributes.ReparsePoint) != 0) return true; if (Directory.GetParent(current) is null) return false; } }
    private static ReadOnlyMemory<byte> WithoutBom(byte[] bytes) => bytes.Length >= 3 && bytes[0] == 0xEF && bytes[1] == 0xBB && bytes[2] == 0xBF ? bytes.AsMemory(3) : bytes;
    private static bool Matches(byte[] bytes, string expected) => CryptographicOperations.FixedTimeEquals(Encoding.ASCII.GetBytes(Convert.ToHexString(SHA256.HashData(bytes))), Encoding.ASCII.GetBytes(expected));
    private static bool Sha(string value) => value.Length == 64 && value.All(c => c is >= '0' and <= '9' or >= 'A' and <= 'F' or >= 'a' and <= 'f');
    private static bool Exact(JsonElement element, string name, string expected) => StringValue(element, name, out var value) && value == expected;
    private static bool ExactKeys(JsonElement element, params string[] expected) => element.ValueKind == JsonValueKind.Object
        && element.EnumerateObject().Select(property => property.Name).OrderBy(name => name, StringComparer.Ordinal)
            .SequenceEqual(expected.OrderBy(name => name, StringComparer.Ordinal), StringComparer.Ordinal);
    private static bool StringValue(JsonElement element, string name, out string value) { value = string.Empty; return element.TryGetProperty(name, out var property) && property.ValueKind == JsonValueKind.String && (value = property.GetString() ?? string.Empty) is not null; }
    private static bool ValidDate(string value) { if (!DatePattern.IsMatch(value)) return false; try { _ = DateTime.ParseExact(value, "yyyyMMdd", CultureInfo.InvariantCulture); return true; } catch (FormatException) { return false; } }
    private static bool ValidHistoricalDate(string value)
    {
        if (!ValidDate(value)) return false;
        var chinaToday = DateOnly.FromDateTime(TimeZoneInfo.ConvertTime(DateTimeOffset.UtcNow, ChinaStandardTime).Date);
        return DateOnly.ParseExact(value, "yyyyMMdd", CultureInfo.InvariantCulture) <= chinaToday;
    }
}
