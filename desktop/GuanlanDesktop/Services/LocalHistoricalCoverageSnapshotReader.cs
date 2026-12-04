using System.Globalization;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using GuanlanDesktop.Models;

namespace GuanlanDesktop.Services;

/// <summary>
/// Reads an application-shipped, hash-anchored coverage summary. The desktop never reads the
/// runtime SQLite database directly and therefore cannot turn retained records into live data.
/// </summary>
public sealed class LocalHistoricalCoverageSnapshotReader
{
    private const string DirectoryRelativePath = "Configuration\\history_coverage_snapshot";
    private const string AnchorRelativePath = "Configuration\\local-history-coverage-trust-anchor.json";
    private const string ManifestFile = "history-coverage-manifest.json";
    private const string SnapshotFile = "history-coverage.snapshot.json";
    private const string AnchorSchema = "guanlan.desktop-history-coverage-trust-anchor.v1";
    private const string ManifestSchema = "guanlan.desktop-history-coverage-manifest.v1";
    private const string SnapshotSchema = "guanlan.desktop-history-coverage-snapshot.v1";
    private static readonly Regex DatePattern = new("^[0-9]{8}$", RegexOptions.Compiled | RegexOptions.CultureInvariant);
    private static readonly Regex IdPattern = new("^[A-Z0-9]{3,32}$", RegexOptions.Compiled | RegexOptions.CultureInvariant);
    private static readonly TimeZoneInfo ChinaStandardTime = TimeZoneInfo.FindSystemTimeZoneById("China Standard Time");

    public LocalHistoricalCoverageSnapshot ReadConfiguredSnapshot() => Read(
        Path.Combine(AppContext.BaseDirectory, DirectoryRelativePath),
        Path.Combine(AppContext.BaseDirectory, AnchorRelativePath));

    public LocalHistoricalCoverageSnapshot Read(string directoryPath, string anchorPath)
    {
        try
        {
            var directory = Path.GetFullPath(directoryPath);
            if (!Directory.Exists(directory) || HasReparsePoint(directory)) return LocalHistoricalCoverageSnapshot.Restricted();
            var anchor = ReadBytes(anchorPath, 64 * 1024);
            if (anchor is null) return LocalHistoricalCoverageSnapshot.Restricted();
            using var anchorJson = JsonDocument.Parse(WithoutBom(anchor));
            if (!ExactKeys(anchorJson.RootElement, "schema", "manifestSha256") || !Exact(anchorJson.RootElement, "schema", AnchorSchema) || !StringValue(anchorJson.RootElement, "manifestSha256", out var manifestHash) || !Sha(manifestHash)) return LocalHistoricalCoverageSnapshot.Restricted();
            var manifest = ReadBytes(Path.Combine(directory, ManifestFile), 64 * 1024);
            if (manifest is null || !Matches(manifest, manifestHash)) return LocalHistoricalCoverageSnapshot.Restricted();
            using var manifestJson = JsonDocument.Parse(WithoutBom(manifest));
            var root = manifestJson.RootElement;
            if (!ExactKeys(root, "schema", "snapshotFile", "snapshotSha256", "createdAt", "expiresAt", "entryCount") || !Exact(root, "schema", ManifestSchema) || !Exact(root, "snapshotFile", SnapshotFile) || !StringValue(root, "snapshotSha256", out var snapshotHash) || !Sha(snapshotHash) || !StringValue(root, "createdAt", out var created) || !StringValue(root, "expiresAt", out var expires) || !DateTimeOffset.TryParse(created, CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out var createdAt) || !DateTimeOffset.TryParse(expires, CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out var expiresAt) || createdAt > DateTimeOffset.UtcNow.AddMinutes(5) || createdAt >= expiresAt || expiresAt <= DateTimeOffset.UtcNow || !root.TryGetProperty("entryCount", out var count) || !count.TryGetInt32(out var entryCount) || entryCount is < 1 or > 500) return LocalHistoricalCoverageSnapshot.Restricted();
            var snapshot = ReadBytes(Path.Combine(directory, SnapshotFile), 256 * 1024);
            return snapshot is null || !Matches(snapshot, snapshotHash) ? LocalHistoricalCoverageSnapshot.Restricted() : ParseSnapshot(snapshot, entryCount, DateOnly.FromDateTime(TimeZoneInfo.ConvertTime(createdAt, ChinaStandardTime).Date));
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException or ArgumentException or FormatException)
        {
            return LocalHistoricalCoverageSnapshot.Restricted();
        }
    }

    private static LocalHistoricalCoverageSnapshot ParseSnapshot(byte[] bytes, int expectedCount, DateOnly snapshotAsOfDate)
    {
        using var document = JsonDocument.Parse(WithoutBom(bytes));
        var root = document.RootElement;
        if (!ExactKeys(root, "schema", "entries") || !Exact(root, "schema", SnapshotSchema) || !root.TryGetProperty("entries", out var array) || array.ValueKind != JsonValueKind.Array || array.GetArrayLength() != expectedCount) return LocalHistoricalCoverageSnapshot.Restricted();
        var entries = new Dictionary<string, LocalHistoricalCoverage>(StringComparer.Ordinal);
        foreach (var item in array.EnumerateArray())
        {
            if (!ExactKeys(item, "canonicalId", "historyState", "startDate", "endDate", "pointCount") || !StringValue(item, "canonicalId", out var id) || !Exact(item, "historyState", "retained_audit_pending") || !StringValue(item, "startDate", out var start) || !StringValue(item, "endDate", out var end) || !item.TryGetProperty("pointCount", out var pointCountJson) || !pointCountJson.TryGetInt32(out var pointCount) || !IdPattern.IsMatch(id) || !ValidDate(start) || !ValidDate(end) || string.CompareOrdinal(start, end) > 0 || pointCount is < 1 or > 10_000_000 || !entries.TryAdd(id, new LocalHistoricalCoverage(id, start, end, pointCount))) return LocalHistoricalCoverageSnapshot.Restricted();
        }
        return LocalHistoricalCoverageSnapshot.Verified(entries, snapshotAsOfDate);
    }

    private static byte[]? ReadBytes(string path, int max)
    {
        try { if (!File.Exists(path) || HasReparsePoint(Path.GetFullPath(path))) return null; using var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read, 4096, FileOptions.SequentialScan); if (stream.Length <= 0 || stream.Length > max) return null; var bytes = GC.AllocateUninitializedArray<byte>((int)stream.Length); var read = 0; while (read < bytes.Length) { var n = stream.Read(bytes, read, bytes.Length - read); if (n == 0) return null; read += n; } return stream.ReadByte() == -1 ? bytes : null; } catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or ArgumentException) { return null; }
    }
    private static bool HasReparsePoint(string path) { for (var current = path; ; current = Directory.GetParent(current)?.FullName ?? string.Empty) { if ((File.GetAttributes(current) & FileAttributes.ReparsePoint) != 0) return true; if (Directory.GetParent(current) is null) return false; } }
    private static ReadOnlyMemory<byte> WithoutBom(byte[] bytes) => bytes.Length >= 3 && bytes[0] == 0xEF && bytes[1] == 0xBB && bytes[2] == 0xBF ? bytes.AsMemory(3) : bytes;
    private static bool Matches(byte[] bytes, string expected) => CryptographicOperations.FixedTimeEquals(Encoding.ASCII.GetBytes(Convert.ToHexString(SHA256.HashData(bytes))), Encoding.ASCII.GetBytes(expected));
    private static bool Sha(string value) => value.Length == 64 && value.All(c => c is >= '0' and <= '9' or >= 'A' and <= 'F' or >= 'a' and <= 'f');
    private static bool Exact(JsonElement element, string name, string expected) => StringValue(element, name, out var value) && value == expected;
    private static bool ExactKeys(JsonElement element, params string[] expected) => element.ValueKind == JsonValueKind.Object && element.EnumerateObject().Select(property => property.Name).OrderBy(name => name, StringComparer.Ordinal).SequenceEqual(expected.OrderBy(name => name, StringComparer.Ordinal), StringComparer.Ordinal);
    private static bool StringValue(JsonElement element, string name, out string value) { value = string.Empty; return element.TryGetProperty(name, out var property) && property.ValueKind == JsonValueKind.String && (value = property.GetString() ?? string.Empty) is not null; }
    private static bool ValidDate(string value) { if (!DatePattern.IsMatch(value)) return false; try { var date = DateOnly.ParseExact(value, "yyyyMMdd", CultureInfo.InvariantCulture); var chinaToday = DateOnly.FromDateTime(TimeZoneInfo.ConvertTime(DateTimeOffset.UtcNow, ChinaStandardTime).Date); return date <= chinaToday; } catch (FormatException) { return false; } }
}
