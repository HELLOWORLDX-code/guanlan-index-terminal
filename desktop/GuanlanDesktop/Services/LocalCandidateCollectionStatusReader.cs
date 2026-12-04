using System.Globalization;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using GuanlanDesktop.Models;

namespace GuanlanDesktop.Services;

/// <summary>
/// Reads only a bounded local candidate-collection summary and validates every
/// referenced artifact digest. This class never opens SQLite, credentials,
/// provider responses for display, or the network. Its result is intentionally
/// not a reviewed-evidence or formal-valuation projection.
/// </summary>
public sealed class LocalCandidateCollectionStatusReader
{
    public const string DefaultCandidateDirectory = @"E:\观澜指数估值软件\guanlan\data\research_candidate_inbox";
    private const string SummarySchema = "guanlan.local-research-candidate-collection.v1";
    private const int MaximumSummaryBytes = 64 * 1024;
    private const int MaximumArtifactBytes = 32 * 1024 * 1024;
    private static readonly Regex SummaryNamePattern = new("^collection-[0-9]{8}-[a-f0-9]{16}\\.json$", RegexOptions.CultureInvariant | RegexOptions.Compiled);
    private static readonly Regex ArtifactNamePattern = new("^tushare-[a-z_]{3,32}-[a-z0-9_-]{1,32}-[0-9]{8}-[a-f0-9]{16}\\.json$", RegexOptions.CultureInvariant | RegexOptions.Compiled);
    private static readonly Regex DatePattern = new("^[0-9]{8}$", RegexOptions.CultureInvariant | RegexOptions.Compiled);
    private static readonly Regex DigestPattern = new("^[a-fA-F0-9]{64}$", RegexOptions.CultureInvariant | RegexOptions.Compiled);
    private static readonly Regex ErrorCodePattern = new("^[a-z0-9_]{3,96}$", RegexOptions.CultureInvariant | RegexOptions.Compiled);
    private static readonly TimeZoneInfo ChinaStandardTime = TimeZoneInfo.FindSystemTimeZoneById("China Standard Time");
    private static readonly HashSet<string> AllowedApis = new(StringComparer.Ordinal)
    {
        "stock_basic", "etf_basic", "fund_basic", "index_weight",
    };

    public LocalCandidateCollectionStatus ReadConfiguredStatus() => Read(DefaultCandidateDirectory);

    public LocalCandidateCollectionStatus Read(string directory)
    {
        try
        {
            if (string.IsNullOrWhiteSpace(directory) || !IsExistingDirectoryWithoutReparsePoints(directory)) return LocalCandidateCollectionStatus.Unavailable();

            var root = Path.GetFullPath(directory);
            var summaries = Directory.EnumerateFiles(root, "collection-*.json", SearchOption.TopDirectoryOnly)
                .Where(path => SummaryNamePattern.IsMatch(Path.GetFileName(path)) && IsExistingFileWithoutReparsePoints(path))
                .Select(path => new FileInfo(path))
                .OrderByDescending(file => file.LastWriteTimeUtc)
                .ThenByDescending(file => file.Name, StringComparer.Ordinal)
                .ToArray();
            if (summaries.Length == 0) return LocalCandidateCollectionStatus.Unavailable();
            if (summaries.Length > 1 && summaries[0].LastWriteTimeUtc == summaries[1].LastWriteTimeUtc) return LocalCandidateCollectionStatus.Restricted();

            var bytes = ReadRegularFileBytes(summaries[0].FullName, MaximumSummaryBytes);
            return bytes is not null && TryReadSummary(bytes, root, out var status)
                ? status
                : LocalCandidateCollectionStatus.Restricted();
        }
        catch (Exception exception) when (exception is IOException or UnauthorizedAccessException or JsonException or ArgumentException or CryptographicException or FormatException)
        {
            return LocalCandidateCollectionStatus.Restricted();
        }
    }

    private static bool TryReadSummary(byte[] bytes, string root, out LocalCandidateCollectionStatus status)
    {
        status = LocalCandidateCollectionStatus.Restricted();
        using var document = ParseUtf8Json(bytes);
        var summary = document.RootElement;
        if (!HasExactKeys(summary, "schema", "asOfDate", "indexWeightWindow", "collectionState", "monitoringOnly", "formalValuation", "databaseWrite", "desktopPublish", "artifacts", "restrictedEndpoints", "restriction")
            || !HasExactString(summary, "schema", SummarySchema)
            || !TryGetString(summary, "asOfDate", out var asOfDate)
            || !IsCurrentOrPastChinaDate(asOfDate)
            || !HasExactString(summary, "formalValuation", "disabled")
            || !TryGetBoolean(summary, "monitoringOnly", out var monitoringOnly) || !monitoringOnly
            || !TryGetBoolean(summary, "databaseWrite", out var databaseWrite) || databaseWrite
            || !TryGetBoolean(summary, "desktopPublish", out var desktopPublish) || desktopPublish
            || !TryGetString(summary, "collectionState", out var collectionState)
            || !summary.TryGetProperty("artifacts", out var artifacts) || artifacts.ValueKind != JsonValueKind.Array
            || !summary.TryGetProperty("restrictedEndpoints", out var restrictedEndpoints) || restrictedEndpoints.ValueKind != JsonValueKind.Array
            || !summary.TryGetProperty("indexWeightWindow", out var window) || !IsValidIndexWeightWindow(window)
            || !TryGetString(summary, "restriction", out var restriction) || !IsSafeText(restriction, 160)
            || artifacts.GetArrayLength() > 9 || restrictedEndpoints.GetArrayLength() > 9) return false;

        var artifactNames = new HashSet<string>(StringComparer.Ordinal);
        foreach (var artifact in artifacts.EnumerateArray())
        {
            if (!TryValidateArtifact(artifact, root, artifactNames)) return false;
        }

        var endpointLabels = new List<string>();
        foreach (var endpoint in restrictedEndpoints.EnumerateArray())
        {
            if (!TryReadRestrictedEndpoint(endpoint, endpointLabels)) return false;
        }

        if (string.Equals(collectionState, "partial_restricted", StringComparison.Ordinal)
            && artifacts.GetArrayLength() > 0 && endpointLabels.Count > 0)
        {
            status = LocalCandidateCollectionStatus.PartialRestricted(artifacts.GetArrayLength(), asOfDate, string.Join("、", endpointLabels));
            return true;
        }
        if (string.Equals(collectionState, "complete_candidate_set", StringComparison.Ordinal)
            && artifacts.GetArrayLength() > 0 && endpointLabels.Count == 0)
        {
            status = LocalCandidateCollectionStatus.CompleteCandidateSet(artifacts.GetArrayLength(), asOfDate);
            return true;
        }
        return false;
    }

    private static bool TryValidateArtifact(JsonElement artifact, string root, ISet<string> names)
    {
        if (!HasExactKeys(artifact, "file", "api", "scope", "sha256", "rowCount", "fields")
            || !TryGetString(artifact, "file", out var fileName)
            || !TryGetString(artifact, "api", out var api)
            || !TryGetString(artifact, "scope", out var scope)
            || !TryGetString(artifact, "sha256", out var expectedDigest)
            || !artifact.TryGetProperty("rowCount", out var rowCount) || !rowCount.TryGetInt32(out var rowCountValue)
            || !artifact.TryGetProperty("fields", out var fields) || fields.ValueKind != JsonValueKind.Array
            || !ArtifactNamePattern.IsMatch(fileName) || !AllowedApis.Contains(api) || !IsSafeText(scope, 32)
            || !DigestPattern.IsMatch(expectedDigest) || rowCountValue is < 0 or > 100_000 || fields.GetArrayLength() is < 1 or > 12
            || !names.Add(fileName)) return false;

        foreach (var field in fields.EnumerateArray())
        {
            if (field.ValueKind != JsonValueKind.String || !Regex.IsMatch(field.GetString() ?? string.Empty, "^[a-z_]{2,32}$", RegexOptions.CultureInvariant)) return false;
        }

        var artifactPath = ResolveChild(root, fileName);
        if (artifactPath is null || !IsExistingFileWithoutReparsePoints(artifactPath)) return false;
        using var stream = new FileStream(artifactPath, FileMode.Open, FileAccess.Read, FileShare.Read, 4096, FileOptions.SequentialScan);
        if (stream.Length <= 0 || stream.Length > MaximumArtifactBytes) return false;
        return FixedTimeHexMatches(SHA256.HashData(stream), expectedDigest);
    }

    private static bool TryReadRestrictedEndpoint(JsonElement endpoint, ICollection<string> labels)
    {
        if (!HasExactKeys(endpoint, "api", "scope", "errorCode")
            || !TryGetString(endpoint, "api", out var api)
            || !TryGetString(endpoint, "scope", out var scope)
            || !TryGetString(endpoint, "errorCode", out var errorCode)
            || !AllowedApis.Contains(api) || !IsSafeText(scope, 32) || !ErrorCodePattern.IsMatch(errorCode)
            || !errorCode.StartsWith($"{api}_", StringComparison.Ordinal)) return false;

        var label = api switch
        {
            "etf_basic" => "ETF 基础资料接口当前受限",
            "fund_basic" => "基金基础资料接口当前受限",
            "index_weight" => "指数成分权重接口当前受限",
            "stock_basic" => "股票基础资料接口当前受限",
            _ => string.Empty,
        };
        if (string.IsNullOrWhiteSpace(label) || labels.Contains(label, StringComparer.Ordinal)) return false;
        labels.Add(label);
        return true;
    }

    private static bool IsValidIndexWeightWindow(JsonElement value) =>
        HasExactKeys(value, "startDate", "endDate")
        && TryGetString(value, "startDate", out var start)
        && TryGetString(value, "endDate", out var end)
        && IsCurrentOrPastChinaDate(start, allowNextWeek: true)
        && IsCurrentOrPastChinaDate(end, allowNextWeek: true)
        && string.CompareOrdinal(start, end) <= 0;

    private static bool IsCurrentOrPastChinaDate(string value, bool allowNextWeek = false)
    {
        if (!DatePattern.IsMatch(value) || !DateOnly.TryParseExact(value, "yyyyMMdd", CultureInfo.InvariantCulture, DateTimeStyles.None, out var date)) return false;
        var today = DateOnly.FromDateTime(TimeZoneInfo.ConvertTime(DateTimeOffset.UtcNow, ChinaStandardTime).Date);
        return date <= today.AddDays(allowNextWeek ? 7 : 0);
    }

    private static string? ResolveChild(string root, string fileName)
    {
        var candidate = Path.GetFullPath(Path.Combine(root, fileName));
        var relative = Path.GetRelativePath(root, candidate);
        return !Path.IsPathRooted(relative) && !relative.StartsWith("..", StringComparison.Ordinal) ? candidate : null;
    }

    private static byte[]? ReadRegularFileBytes(string path, int maximumBytes)
    {
        if (!IsExistingFileWithoutReparsePoints(path)) return null;
        using var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read, 4096, FileOptions.SequentialScan);
        if (stream.Length <= 0 || stream.Length > maximumBytes) return null;
        var bytes = GC.AllocateUninitializedArray<byte>((int)stream.Length);
        var offset = 0;
        while (offset < bytes.Length)
        {
            var read = stream.Read(bytes, offset, bytes.Length - offset);
            if (read == 0) return null;
            offset += read;
        }
        return stream.ReadByte() == -1 ? bytes : null;
    }

    private static bool IsExistingDirectoryWithoutReparsePoints(string path) => Directory.Exists(path) && !HasReparsePointInPath(Path.GetFullPath(path));
    private static bool IsExistingFileWithoutReparsePoints(string path) => File.Exists(path) && !HasReparsePointInPath(Path.GetFullPath(path));
    private static bool HasReparsePointInPath(string fullPath)
    {
        for (var current = fullPath; ; current = Directory.GetParent(current)?.FullName ?? string.Empty)
        {
            if ((File.GetAttributes(current) & FileAttributes.ReparsePoint) != 0) return true;
            if (Directory.GetParent(current) is null) return false;
        }
    }

    private static JsonDocument ParseUtf8Json(ReadOnlyMemory<byte> bytes) => JsonDocument.Parse(bytes.Length >= 3 && bytes.Span[0] == 0xEF && bytes.Span[1] == 0xBB && bytes.Span[2] == 0xBF ? bytes[3..] : bytes);
    private static bool HasExactKeys(JsonElement item, params string[] expected) => item.ValueKind == JsonValueKind.Object && item.EnumerateObject().Select(property => property.Name).Order(StringComparer.Ordinal).SequenceEqual(expected.Order(StringComparer.Ordinal), StringComparer.Ordinal);
    private static bool HasExactString(JsonElement item, string name, string expected) => TryGetString(item, name, out var actual) && string.Equals(actual, expected, StringComparison.Ordinal);
    private static bool TryGetString(JsonElement item, string name, out string value) { value = string.Empty; return item.TryGetProperty(name, out var property) && property.ValueKind == JsonValueKind.String && (value = property.GetString() ?? string.Empty) is not null; }
    private static bool TryGetBoolean(JsonElement item, string name, out bool value)
    {
        value = false;
        if (!item.TryGetProperty(name, out var property) || property.ValueKind is not (JsonValueKind.True or JsonValueKind.False)) return false;
        value = property.GetBoolean();
        return true;
    }
    private static bool IsSafeText(string value, int maximum) => !string.IsNullOrWhiteSpace(value) && value.Length <= maximum && value.All(character => !char.IsControl(character));
    private static bool FixedTimeHexMatches(byte[] actual, string expected) => CryptographicOperations.FixedTimeEquals(Encoding.ASCII.GetBytes(Convert.ToHexString(actual)), Encoding.ASCII.GetBytes(expected.ToUpperInvariant()));
}
