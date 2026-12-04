using System.Globalization;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using GuanlanDesktop.Models;

namespace GuanlanDesktop.Services;

/// <summary>
/// Reads a DPAPI/HMAC-protected runtime projection of retained basic-metric
/// coverage. The projection deliberately contains field names, dates and
/// counts only; it never exposes values, a provider response, a URL, a token,
/// a score, a percentile or a valuation conclusion.
/// </summary>
public sealed class LocalRuntimeMetricCoverageSnapshotReader
{
    public const string DefaultSnapshotDirectory = @"E:\观澜指数估值软件\guanlan\runtime\desktop_metric_coverage";
    private const string KeyFileName = "metric-coverage-key.dpapi.json";
    private const string EnvelopeFileName = "metric-coverage.envelope.json";
    private const string KeySchema = "guanlan.desktop-runtime-metrics-key.v1";
    private const string EnvelopeSchema = "guanlan.desktop-runtime-metrics-envelope.v1";
    private const string PayloadSchemaV1 = "guanlan.desktop-runtime-metrics.v1";
    private const string PayloadSchemaV2 = "guanlan.desktop-runtime-metrics.v2";
    private const int MaximumKeyBytes = 16 * 1024;
    private const int MaximumEnvelopeBytes = 256 * 1024;
    private static readonly Regex IdPattern = new("^[A-Z0-9]{3,32}$", RegexOptions.CultureInvariant | RegexOptions.Compiled);
    private static readonly Regex DatePattern = new("^[0-9]{8}$", RegexOptions.CultureInvariant | RegexOptions.Compiled);
    private static readonly IReadOnlySet<string> AllowedFields = new HashSet<string>(StringComparer.Ordinal)
    { "PE", "PB", "PS", "DY", "ROE", "盈利收益率" };
    private static readonly TimeZoneInfo ChinaStandardTime = TimeZoneInfo.FindSystemTimeZoneById("China Standard Time");

    public LocalRuntimeMetricCoverageReadResult ReadConfiguredSnapshot(IReadOnlySet<string> allowedCanonicalIds) =>
        Read(DefaultSnapshotDirectory, allowedCanonicalIds);

    public LocalRuntimeMetricCoverageReadResult Read(string directory, IReadOnlySet<string> allowedCanonicalIds)
    {
        try
        {
            var allowed = NormalizeAllowedIds(allowedCanonicalIds);
            if (allowed.Count == 0) return LocalRuntimeMetricCoverageReadResult.Restricted();
            if (string.IsNullOrWhiteSpace(directory) || !Directory.Exists(directory)) return LocalRuntimeMetricCoverageReadResult.Unavailable();
            if (HasReparsePointInPath(Path.GetFullPath(directory))) return LocalRuntimeMetricCoverageReadResult.Restricted();
            var root = Path.GetFullPath(directory);
            var keyPath = ResolveChild(root, KeyFileName);
            var envelopePath = ResolveChild(root, EnvelopeFileName);
            if (keyPath is null || envelopePath is null) return LocalRuntimeMetricCoverageReadResult.Restricted();
            var keyExists = File.Exists(keyPath);
            var envelopeExists = File.Exists(envelopePath);
            if (!keyExists && !envelopeExists) return LocalRuntimeMetricCoverageReadResult.Unavailable();
            var keyBytes = ReadRegularFileBytes(keyPath, MaximumKeyBytes);
            var envelopeBytes = ReadRegularFileBytes(envelopePath, MaximumEnvelopeBytes);
            if (keyBytes is null || envelopeBytes is null || !TryReadKey(keyBytes, out var key)) return LocalRuntimeMetricCoverageReadResult.Restricted();
            return TryReadEnvelope(envelopeBytes, key, allowed, out var snapshot)
                ? LocalRuntimeMetricCoverageReadResult.Verified(snapshot)
                : LocalRuntimeMetricCoverageReadResult.Restricted();
        }
        catch (Exception exception) when (exception is IOException or UnauthorizedAccessException or JsonException or ArgumentException or CryptographicException or FormatException)
        {
            return LocalRuntimeMetricCoverageReadResult.Restricted();
        }
    }

    private static bool TryReadKey(byte[] bytes, out byte[] key)
    {
        key = [];
        using var document = ParseUtf8Json(bytes);
        var root = document.RootElement;
        if (!HasExactKeys(root, "schema", "protectedKeyBase64") || !HasExactString(root, "schema", KeySchema) || !TryGetString(root, "protectedKeyBase64", out var encoded)) return false;
        try
        {
            key = CurrentUserDpapi.Unprotect(Convert.FromBase64String(encoded));
            return key.Length == 32;
        }
        catch (FormatException) { return false; }
    }

    private static bool TryReadEnvelope(byte[] bytes, byte[] key, IReadOnlySet<string> allowed, out LocalMetricCoverageSnapshot snapshot)
    {
        snapshot = LocalMetricCoverageSnapshot.Restricted();
        using var envelopeDocument = ParseUtf8Json(bytes);
        var envelope = envelopeDocument.RootElement;
        if (!HasExactKeys(envelope, "schema", "payloadBase64", "payloadSha256", "hmacSha256")
            || !HasExactString(envelope, "schema", EnvelopeSchema)
            || !TryGetString(envelope, "payloadBase64", out var encodedPayload)
            || !TryGetString(envelope, "payloadSha256", out var payloadHash)
            || !TryGetString(envelope, "hmacSha256", out var hmacHash)
            || !IsHexDigest(payloadHash) || !IsHexDigest(hmacHash)) return false;
        byte[] payload;
        try { payload = Convert.FromBase64String(encodedPayload); }
        catch (FormatException) { return false; }
        if (payload.Length is 0 or > MaximumEnvelopeBytes
            || !FixedTimeHexMatches(SHA256.HashData(payload), payloadHash)
            || !FixedTimeHexMatches(HMACSHA256.HashData(key, payload), hmacHash)) return false;

        using var payloadDocument = ParseUtf8Json(payload);
        var root = payloadDocument.RootElement;
        if (!TryGetString(root, "schema", out var schema)
            || (schema != PayloadSchemaV1 && schema != PayloadSchemaV2)
            || !HasExactKeys(root, "schema", "generatedAt", "expiresAt", "entries")
            || !TryGetString(root, "generatedAt", out var generatedText)
            || !TryGetString(root, "expiresAt", out var expiresText)
            || !DateTimeOffset.TryParse(generatedText, CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out var generatedAt)
            || !DateTimeOffset.TryParse(expiresText, CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out var expiresAt)
            || generatedAt > DateTimeOffset.UtcNow.AddMinutes(5)
            || generatedAt >= expiresAt
            || expiresAt <= DateTimeOffset.UtcNow
            || expiresAt - generatedAt > TimeSpan.FromDays(8)
            || !root.TryGetProperty("entries", out var entriesElement)
            || entriesElement.ValueKind != JsonValueKind.Array
            || entriesElement.GetArrayLength() > 299) return false;

        var entries = new Dictionary<string, LocalMetricCoverage>(StringComparer.Ordinal);
        foreach (var item in entriesElement.EnumerateArray())
        {
            if (!TryReadEntry(item, allowed, schema == PayloadSchemaV2, out var entry) || !entries.TryAdd(entry.CanonicalId, entry)) return false;
        }
        snapshot = LocalMetricCoverageSnapshot.Verified(entries);
        return true;
    }

    private static bool TryReadEntry(
        JsonElement item,
        IReadOnlySet<string> allowed,
        bool hasPerFieldCoverage,
        out LocalMetricCoverage entry)
    {
        entry = default!;
        if ((!hasPerFieldCoverage && !HasExactKeys(item, "canonicalId", "metricsState", "startDate", "endDate", "fieldNames", "recordCount"))
            || (hasPerFieldCoverage && !HasExactKeys(item, "canonicalId", "metricsState", "startDate", "endDate", "fieldNames", "recordCount", "fieldCoverage"))
            || !TryGetString(item, "canonicalId", out var id)
            || !HasExactString(item, "metricsState", "retained_audit_pending")
            || !TryGetString(item, "startDate", out var start)
            || !TryGetString(item, "endDate", out var end)
            || !item.TryGetProperty("fieldNames", out var fieldsElement)
            || fieldsElement.ValueKind != JsonValueKind.Array
            || !item.TryGetProperty("recordCount", out var countElement)
            || !countElement.TryGetInt32(out var count)
            || !IsAllowedIdentity(id, allowed)
            || !IsCurrentOrPastChinaTradeDate(start)
            || !IsCurrentOrPastChinaTradeDate(end)
            || string.CompareOrdinal(start, end) > 0
            || count is < 1 or > 10_000_000) return false;
        var fields = fieldsElement.EnumerateArray().Select(field => field.GetString() ?? string.Empty).ToArray();
        if (fields.Length is < 1 or > 6 || fields.Any(field => !AllowedFields.Contains(field)) || fields.Distinct(StringComparer.Ordinal).Count() != fields.Length) return false;
        IReadOnlyDictionary<string, LocalMetricFieldCoverage> fieldCoverage =
            new Dictionary<string, LocalMetricFieldCoverage>(StringComparer.Ordinal);
        if (hasPerFieldCoverage
            && (!item.TryGetProperty("fieldCoverage", out var coverageElement)
                || !TryReadFieldCoverage(coverageElement, fields, start, end, count, out fieldCoverage))) return false;
        entry = new LocalMetricCoverage(id, start, end, fields.OrderBy(field => field, StringComparer.Ordinal).ToArray(), count)
        {
            FieldCoverageByName = fieldCoverage,
        };
        return true;
    }

    /// <summary>
    /// Validates per-field counts and date coverage without accepting a single
    /// market value. The aggregate entry and its field rows must reconcile so
    /// a producer cannot add a silently broader historical range for one field.
    /// </summary>
    private static bool TryReadFieldCoverage(
        JsonElement element,
        IReadOnlyCollection<string> fields,
        string entryStart,
        string entryEnd,
        int entryCount,
        out IReadOnlyDictionary<string, LocalMetricFieldCoverage> fieldCoverage)
    {
        fieldCoverage = new Dictionary<string, LocalMetricFieldCoverage>(StringComparer.Ordinal);
        if (element.ValueKind != JsonValueKind.Array || element.GetArrayLength() != fields.Count) return false;
        var result = new Dictionary<string, LocalMetricFieldCoverage>(StringComparer.Ordinal);
        var total = 0;
        foreach (var item in element.EnumerateArray())
        {
            if (!HasExactKeys(item, "fieldName", "startDate", "endDate", "recordCount")
                || !TryGetString(item, "fieldName", out var field)
                || !TryGetString(item, "startDate", out var start)
                || !TryGetString(item, "endDate", out var end)
                || !item.TryGetProperty("recordCount", out var countElement)
                || !countElement.TryGetInt32(out var count)
                || !fields.Contains(field, StringComparer.Ordinal)
                || !IsCurrentOrPastChinaTradeDate(start)
                || !IsCurrentOrPastChinaTradeDate(end)
                || string.CompareOrdinal(start, end) > 0
                || string.CompareOrdinal(start, entryStart) < 0
                || string.CompareOrdinal(end, entryEnd) > 0
                || count is < 1 or > 10_000_000
                || !result.TryAdd(field, new LocalMetricFieldCoverage(field, start, end, count))) return false;
            checked { total += count; }
        }
        if (total != entryCount || !result.Keys.ToHashSet(StringComparer.Ordinal).SetEquals(fields)) return false;
        fieldCoverage = result;
        return true;
    }

    private static IReadOnlySet<string> NormalizeAllowedIds(IReadOnlySet<string> allowedIds)
    {
        if (allowedIds.Count is 0 or > 299) return new HashSet<string>(StringComparer.Ordinal);
        var result = new HashSet<string>(StringComparer.Ordinal);
        foreach (var id in allowedIds)
        {
            if (!IsAllowedIdentity(id, allowedIds) || !result.Add(id)) return new HashSet<string>(StringComparer.Ordinal);
        }
        return result;
    }

    private static bool IsAllowedIdentity(string id, IReadOnlySet<string> allowed) =>
        !string.IsNullOrWhiteSpace(id) && IdPattern.IsMatch(id) && !id.Contains("930903", StringComparison.Ordinal) && allowed.Contains(id);
    private static bool IsCurrentOrPastChinaTradeDate(string value)
    {
        if (!DatePattern.IsMatch(value) || !DateOnly.TryParseExact(value, "yyyyMMdd", CultureInfo.InvariantCulture, DateTimeStyles.None, out var date)) return false;
        var today = DateOnly.FromDateTime(TimeZoneInfo.ConvertTime(DateTimeOffset.UtcNow, ChinaStandardTime).Date);
        return date <= today;
    }

    private static string? ResolveChild(string root, string fileName)
    {
        var candidate = Path.GetFullPath(Path.Combine(root, fileName));
        var relative = Path.GetRelativePath(root, candidate);
        return !Path.IsPathRooted(relative) && !relative.StartsWith("..", StringComparison.Ordinal) ? candidate : null;
    }

    private static byte[]? ReadRegularFileBytes(string path, int maximumBytes)
    {
        if (!File.Exists(path) || HasReparsePointInPath(Path.GetFullPath(path))) return null;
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
    private static bool IsHexDigest(string value) => value.Length == 64 && value.All(character => character is >= '0' and <= '9' or >= 'a' and <= 'f' or >= 'A' and <= 'F');
    private static bool FixedTimeHexMatches(byte[] actual, string expected) => CryptographicOperations.FixedTimeEquals(Encoding.ASCII.GetBytes(Convert.ToHexString(actual)), Encoding.ASCII.GetBytes(expected.ToUpperInvariant()));
}

public sealed record LocalRuntimeMetricCoverageReadResult(
    LocalRuntimeMetricCoverageState State,
    LocalMetricCoverageSnapshot Snapshot)
{
    public static LocalRuntimeMetricCoverageReadResult Unavailable() => new(LocalRuntimeMetricCoverageState.Unavailable, LocalMetricCoverageSnapshot.Restricted());
    public static LocalRuntimeMetricCoverageReadResult Restricted() => new(LocalRuntimeMetricCoverageState.Restricted, LocalMetricCoverageSnapshot.Restricted());
    public static LocalRuntimeMetricCoverageReadResult Verified(LocalMetricCoverageSnapshot snapshot) => new(LocalRuntimeMetricCoverageState.Verified, snapshot);
}

public enum LocalRuntimeMetricCoverageState
{
    Unavailable,
    Restricted,
    Verified,
}
