using System.Globalization;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using GuanlanDesktop.Models;

namespace GuanlanDesktop.Services;

/// <summary>
/// Reads a DPAPI/HMAC-authenticated, bounded projection of retained historical
/// PE/PB observations. A valid projection is still not formal valuation input:
/// every entry must retain the exact pending-definition state.
/// </summary>
public sealed class LocalRetainedMetricObservationSnapshotReader
{
    public const string DefaultSnapshotDirectory = @"E:\观澜指数估值软件\guanlan\runtime\desktop_monitoring_status";
    private const string KeyFileName = "monitoring-status-key.dpapi.json";
    private const string EnvelopeFileName = "retained-metric-observations.envelope.json";
    private const string KeySchema = "guanlan.desktop-monitoring-status-key.v1";
    private const string EnvelopeSchema = "guanlan.desktop-retained-metric-observations-envelope.v1";
    private const string PayloadSchema = "guanlan.desktop-retained-metric-observations.v1";
    private const string RetainedState = "retained_definition_pending";
    private const int MaximumKeyBytes = 16 * 1024;
    private const int MaximumEnvelopeBytes = 128 * 1024;
    private const double MaximumAbsoluteValue = 1_000_000_000d;
    private static readonly Regex CanonicalIdPattern = new("^[A-Z0-9]{6,24}$", RegexOptions.CultureInvariant | RegexOptions.Compiled);
    private static readonly Regex DatePattern = new("^[0-9]{8}$", RegexOptions.CultureInvariant | RegexOptions.Compiled);
    private static readonly IReadOnlySet<string> AllowedMetrics = new HashSet<string>(StringComparer.Ordinal) { "PE", "PB" };
    private static readonly TimeZoneInfo ChinaStandardTime = TimeZoneInfo.FindSystemTimeZoneById("China Standard Time");

    public LocalRetainedMetricObservationSnapshotResult ReadConfiguredSnapshot(IReadOnlySet<string> allowedCanonicalIds) =>
        Read(DefaultSnapshotDirectory, allowedCanonicalIds);

    public LocalRetainedMetricObservationSnapshotResult Read(string directory, IReadOnlySet<string> allowedCanonicalIds)
    {
        try
        {
            var allowed = NormalizeAllowedIds(allowedCanonicalIds);
            if (allowed.Count == 0 || string.IsNullOrWhiteSpace(directory) || !IsDirectoryWithoutReparsePoints(directory))
            {
                return LocalRetainedMetricObservationSnapshotResult.Unavailable();
            }
            var root = Path.GetFullPath(directory);
            var keyBytes = ReadRegularFile(ResolveChild(root, KeyFileName), MaximumKeyBytes);
            var envelopeBytes = ReadRegularFile(ResolveChild(root, EnvelopeFileName), MaximumEnvelopeBytes);
            if (keyBytes is null || envelopeBytes is null || !TryReadKey(keyBytes, out var key))
            {
                return LocalRetainedMetricObservationSnapshotResult.Restricted();
            }
            return TryReadEnvelope(envelopeBytes, key, allowed, out var result)
                ? result
                : LocalRetainedMetricObservationSnapshotResult.Restricted();
        }
        catch (Exception exception) when (exception is IOException or UnauthorizedAccessException or JsonException or ArgumentException or CryptographicException or FormatException)
        {
            return LocalRetainedMetricObservationSnapshotResult.Restricted();
        }
    }

    private static bool TryReadKey(ReadOnlyMemory<byte> bytes, out byte[] key)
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

    private static bool TryReadEnvelope(byte[] bytes, byte[] key, IReadOnlySet<string> allowed, out LocalRetainedMetricObservationSnapshotResult result)
    {
        result = LocalRetainedMetricObservationSnapshotResult.Restricted();
        using var document = ParseUtf8Json(bytes);
        var root = document.RootElement;
        if (!HasExactKeys(root, "schema", "payloadBase64", "payloadSha256", "hmacSha256")
            || !HasExactString(root, "schema", EnvelopeSchema)
            || !TryGetString(root, "payloadBase64", out var encoded)
            || !TryGetString(root, "payloadSha256", out var digest)
            || !TryGetString(root, "hmacSha256", out var hmac)
            || !IsDigest(digest) || !IsDigest(hmac)) return false;
        byte[] payload;
        try { payload = Convert.FromBase64String(encoded); }
        catch (FormatException) { return false; }
        if (payload.Length is 0 or > MaximumEnvelopeBytes
            || !FixedTimeHexMatches(SHA256.HashData(payload), digest)
            || !FixedTimeHexMatches(HMACSHA256.HashData(key, payload), hmac)) return false;
        using var payloadDocument = ParseUtf8Json(payload);
        var body = payloadDocument.RootElement;
        if (!HasExactKeys(body, "schema", "generatedAt", "expiresAt", "entries")
            || !HasExactString(body, "schema", PayloadSchema)
            || !TryGetString(body, "generatedAt", out var generated)
            || !TryGetString(body, "expiresAt", out var expires)
            || !body.TryGetProperty("entries", out var entriesElement)
            || entriesElement.ValueKind != JsonValueKind.Array
            || entriesElement.GetArrayLength() > allowed.Count
            || !DateTimeOffset.TryParse(generated, CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out var generatedAt)
            || !DateTimeOffset.TryParse(expires, CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out var expiresAt)
            || generatedAt > DateTimeOffset.UtcNow.AddMinutes(5)
            || generatedAt >= expiresAt
            || expiresAt <= DateTimeOffset.UtcNow
            || expiresAt - generatedAt > TimeSpan.FromDays(8)) return false;
        var entries = new Dictionary<string, IReadOnlyList<LocalRetainedMetricObservation>>(StringComparer.Ordinal);
        foreach (var item in entriesElement.EnumerateArray())
        {
            if (!TryReadEntry(item, allowed, out var id, out var observations) || !entries.TryAdd(id, observations)) return false;
        }
        result = LocalRetainedMetricObservationSnapshotResult.Verified(entries);
        return true;
    }

    private static bool TryReadEntry(JsonElement item, IReadOnlySet<string> allowed, out string id, out IReadOnlyList<LocalRetainedMetricObservation> observations)
    {
        id = string.Empty;
        observations = [];
        if (!HasExactKeys(item, "canonicalId", "observations")
            || !TryGetString(item, "canonicalId", out id)
            || !CanonicalIdPattern.IsMatch(id) || id.Contains("930903", StringComparison.Ordinal) || !allowed.Contains(id)
            || !item.TryGetProperty("observations", out var observationsElement)
            || observationsElement.ValueKind != JsonValueKind.Array
            || observationsElement.GetArrayLength() is < 1 or > 2) return false;
        var result = new List<LocalRetainedMetricObservation>(observationsElement.GetArrayLength());
        var seen = new HashSet<string>(StringComparer.Ordinal);
        foreach (var observation in observationsElement.EnumerateArray())
        {
            if (!HasExactKeys(observation, "metric", "dataDate", "value", "state")
                || !TryGetString(observation, "metric", out var metric)
                || !TryGetString(observation, "dataDate", out var date)
                || !TryGetString(observation, "state", out var state)
                || !observation.TryGetProperty("value", out var valueElement)
                || !valueElement.TryGetDouble(out var value)
                || !AllowedMetrics.Contains(metric) || !seen.Add(metric)
                || !DatePattern.IsMatch(date) || !IsCurrentOrPastChinaDate(date)
                || !string.Equals(state, RetainedState, StringComparison.Ordinal)
                || !IsMetricValue(metric, value)) return false;
            result.Add(new LocalRetainedMetricObservation(metric, date, value, state));
        }
        observations = result.OrderBy(value => value.Metric, StringComparer.Ordinal).ToArray();
        return true;
    }

    private static IReadOnlySet<string> NormalizeAllowedIds(IReadOnlySet<string> ids)
    {
        if (ids.Count is 0 or > 299) return new HashSet<string>(StringComparer.Ordinal);
        var result = new HashSet<string>(StringComparer.Ordinal);
        foreach (var id in ids)
        {
            if (string.IsNullOrWhiteSpace(id) || !CanonicalIdPattern.IsMatch(id) || id.Contains("930903", StringComparison.Ordinal) || !result.Add(id)) return new HashSet<string>(StringComparer.Ordinal);
        }
        return result;
    }

    private static bool IsMetricValue(string metric, double value) => double.IsFinite(value)
        && Math.Abs(value) <= MaximumAbsoluteValue
        && (metric != "PB" || value > 0d);
    private static bool IsCurrentOrPastChinaDate(string value) => DateOnly.TryParseExact(value, "yyyyMMdd", CultureInfo.InvariantCulture, DateTimeStyles.None, out var date)
        && date <= DateOnly.FromDateTime(TimeZoneInfo.ConvertTime(DateTimeOffset.UtcNow, ChinaStandardTime).Date);
    private static string? ResolveChild(string root, string name)
    {
        var candidate = Path.GetFullPath(Path.Combine(root, name));
        var relative = Path.GetRelativePath(root, candidate);
        return !Path.IsPathRooted(relative) && !relative.StartsWith("..", StringComparison.Ordinal) ? candidate : null;
    }
    private static byte[]? ReadRegularFile(string? path, int maximum)
    {
        if (path is null || !IsFileWithoutReparsePoints(path)) return null;
        using var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read, 4096, FileOptions.SequentialScan);
        if (stream.Length <= 0 || stream.Length > maximum) return null;
        var result = GC.AllocateUninitializedArray<byte>((int)stream.Length);
        for (var offset = 0; offset < result.Length;)
        {
            var read = stream.Read(result, offset, result.Length - offset);
            if (read == 0) return null;
            offset += read;
        }
        return stream.ReadByte() == -1 ? result : null;
    }
    private static bool IsDirectoryWithoutReparsePoints(string path) => Directory.Exists(path) && !HasReparsePoint(Path.GetFullPath(path));
    private static bool IsFileWithoutReparsePoints(string path) => File.Exists(path) && !HasReparsePoint(Path.GetFullPath(path));
    private static bool HasReparsePoint(string path)
    {
        for (var current = path; ;)
        {
            if ((File.GetAttributes(current) & FileAttributes.ReparsePoint) != 0) return true;
            var parent = Directory.GetParent(current);
            if (parent is null) return false;
            current = parent.FullName;
        }
    }
    private static JsonDocument ParseUtf8Json(ReadOnlyMemory<byte> bytes) => JsonDocument.Parse(bytes.Length >= 3 && bytes.Span[0] == 0xEF && bytes.Span[1] == 0xBB && bytes.Span[2] == 0xBF ? bytes[3..] : bytes);
    private static bool HasExactKeys(JsonElement item, params string[] expected) => item.ValueKind == JsonValueKind.Object && item.EnumerateObject().Select(property => property.Name).Order(StringComparer.Ordinal).SequenceEqual(expected.Order(StringComparer.Ordinal), StringComparer.Ordinal);
    private static bool HasExactString(JsonElement item, string name, string expected) => TryGetString(item, name, out var actual) && string.Equals(actual, expected, StringComparison.Ordinal);
    private static bool TryGetString(JsonElement item, string name, out string value) { value = string.Empty; return item.TryGetProperty(name, out var property) && property.ValueKind == JsonValueKind.String && (value = property.GetString() ?? string.Empty) is not null; }
    private static bool IsDigest(string value) => value.Length == 64 && value.All(character => character is >= '0' and <= '9' or >= 'a' and <= 'f' or >= 'A' and <= 'F');
    private static bool FixedTimeHexMatches(byte[] actual, string expected) => CryptographicOperations.FixedTimeEquals(Encoding.ASCII.GetBytes(Convert.ToHexString(actual)), Encoding.ASCII.GetBytes(expected.ToUpperInvariant()));
}