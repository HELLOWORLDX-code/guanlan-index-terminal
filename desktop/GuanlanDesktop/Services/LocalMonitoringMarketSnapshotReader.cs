using System.Globalization;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using GuanlanDesktop.Models;

namespace GuanlanDesktop.Services;

/// <summary>
/// Reads the DPAPI-authenticated market projection emitted only after a local
/// monitoring row, its batch and its accepted licence/receipt close together.
/// The desktop never opens the runtime database or provider response.
/// </summary>
public sealed class LocalMonitoringMarketSnapshotReader
{
    public const string DefaultSnapshotDirectory = @"E:\观澜指数估值软件\guanlan\runtime\desktop_monitoring_status";
    private const string KeyFileName = "monitoring-status-key.dpapi.json";
    private const string EnvelopeFileName = "monitoring-market.envelope.json";
    private const string KeySchema = "guanlan.desktop-monitoring-status-key.v1";
    private const string EnvelopeSchema = "guanlan.desktop-monitoring-market-envelope.v1";
    private const string PayloadSchema = "guanlan.desktop-monitoring-market.v1";
    private const int MaximumVaultBytes = 16 * 1024;
    private const int MaximumEnvelopeBytes = 128 * 1024;
    private const double MaximumPrice = 1_000_000_000d;
    private static readonly TimeZoneInfo ChinaStandardTime = TimeZoneInfo.FindSystemTimeZoneById("China Standard Time");
    private static readonly Regex CanonicalIdPattern = new("^[A-Z0-9]{6,24}$", RegexOptions.CultureInvariant | RegexOptions.Compiled);
    private static readonly Regex TradeDatePattern = new("^[0-9]{8}$", RegexOptions.CultureInvariant | RegexOptions.Compiled);
    private static readonly IReadOnlySet<string> DefaultExpectedIds = new HashSet<string>(StringComparer.Ordinal)
    {
        "000300", "000905", "000922", "H30269", "399971",
    };

    public LocalMonitoringMarketSnapshotResult ReadConfiguredSnapshot(IReadOnlySet<string>? allowedCanonicalIds = null) =>
        Read(DefaultSnapshotDirectory, allowedCanonicalIds);

    public LocalMonitoringMarketSnapshotResult Read(string directory, IReadOnlySet<string>? allowedCanonicalIds = null)
    {
        try
        {
            var allowed = NormalizeAllowedIds(allowedCanonicalIds ?? DefaultExpectedIds);
            if (allowed.Count == 0 || string.IsNullOrWhiteSpace(directory) || !IsDirectoryWithoutReparsePoints(directory))
            {
                return LocalMonitoringMarketSnapshotResult.Unavailable();
            }
            var root = Path.GetFullPath(directory);
            var keyBytes = ReadRegularFile(ResolveChild(root, KeyFileName), MaximumVaultBytes);
            var envelopeBytes = ReadRegularFile(ResolveChild(root, EnvelopeFileName), MaximumEnvelopeBytes);
            if (keyBytes is null || envelopeBytes is null || !TryReadKey(keyBytes, out var key))
            {
                return LocalMonitoringMarketSnapshotResult.Restricted();
            }
            return TryReadEnvelope(envelopeBytes, key, allowed, out var result)
                ? result
                : LocalMonitoringMarketSnapshotResult.Restricted();
        }
        catch (Exception exception) when (exception is IOException or UnauthorizedAccessException or JsonException or ArgumentException or CryptographicException or FormatException)
        {
            return LocalMonitoringMarketSnapshotResult.Restricted();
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

    private static bool TryReadEnvelope(ReadOnlyMemory<byte> bytes, byte[] key, IReadOnlySet<string> allowed, out LocalMonitoringMarketSnapshotResult result)
    {
        result = LocalMonitoringMarketSnapshotResult.Restricted();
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
            || !body.TryGetProperty("entries", out var items)
            || items.ValueKind != JsonValueKind.Array
            || items.GetArrayLength() > allowed.Count
            || !DateTimeOffset.TryParse(generated, CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out var generatedAt)
            || !DateTimeOffset.TryParse(expires, CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out var expiresAt)
            || generatedAt > expiresAt || generatedAt > DateTimeOffset.UtcNow.AddMinutes(5)
            || expiresAt <= DateTimeOffset.UtcNow || expiresAt - generatedAt > TimeSpan.FromHours(49)) return false;
        var mapped = new Dictionary<string, LocalMonitoringMarketPoint>(StringComparer.Ordinal);
        foreach (var item in items.EnumerateArray())
        {
            if (!TryReadEntry(item, allowed, out var id, out var point) || !mapped.TryAdd(id, point)) return false;
        }
        result = LocalMonitoringMarketSnapshotResult.Verified(mapped);
        return true;
    }

    private static bool TryReadEntry(JsonElement item, IReadOnlySet<string> allowed, out string id, out LocalMonitoringMarketPoint point)
    {
        id = string.Empty;
        point = default!;
        if (!HasExactKeys(item, "canonicalId", "dataDate", "close", "previousClose", "percentChange")
            || !TryGetString(item, "canonicalId", out id)
            || !TryGetString(item, "dataDate", out var date)
            || !CanonicalIdPattern.IsMatch(id) || id.Contains("930903", StringComparison.Ordinal) || !allowed.Contains(id)
            || !TradeDatePattern.IsMatch(date) || !IsCurrentOrPastChinaDate(date)
            || !item.TryGetProperty("close", out var closeElement) || !closeElement.TryGetDouble(out var close)
            || !item.TryGetProperty("previousClose", out var previousElement) || !previousElement.TryGetDouble(out var previous)
            || !item.TryGetProperty("percentChange", out var changeElement) || !changeElement.TryGetDouble(out var change)
            || !IsPrice(close) || !IsPrice(previous) || !double.IsFinite(change) || Math.Abs(change) > 1_000_000d) return false;
        var derived = (close - previous) / previous * 100d;
        if (!double.IsFinite(derived) || Math.Abs(derived - change) > 0.00001d) return false;
        point = new LocalMonitoringMarketPoint(date, close, previous, change);
        return true;
    }

    private static IReadOnlySet<string> NormalizeAllowedIds(IReadOnlySet<string> ids)
    {
        if (ids.Count is 0 or > 299) return new HashSet<string>(StringComparer.Ordinal);
        var normalized = new HashSet<string>(StringComparer.Ordinal);
        foreach (var id in ids)
        {
            if (string.IsNullOrWhiteSpace(id) || !CanonicalIdPattern.IsMatch(id) || id.Contains("930903", StringComparison.Ordinal) || !normalized.Add(id)) return new HashSet<string>(StringComparer.Ordinal);
        }
        return normalized;
    }

    private static bool IsPrice(double value) => double.IsFinite(value) && value > 0d && value <= MaximumPrice;
    private static bool IsCurrentOrPastChinaDate(string date) => DateOnly.TryParseExact(date, "yyyyMMdd", CultureInfo.InvariantCulture, DateTimeStyles.None, out var parsed)
        && parsed <= DateOnly.FromDateTime(TimeZoneInfo.ConvertTime(DateTimeOffset.UtcNow, ChinaStandardTime).Date);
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
    private static bool IsDirectoryWithoutReparsePoints(string path) => Directory.Exists(path) && !HasReparsePoint(Path.GetFullPath(path), true);
    private static bool IsFileWithoutReparsePoints(string path) => File.Exists(path) && !HasReparsePoint(Path.GetFullPath(path), true);
    private static bool HasReparsePoint(string path, bool includeLeaf)
    {
        var current = includeLeaf ? path : Path.GetDirectoryName(path) ?? throw new ArgumentException("Path has no parent.");
        while (true)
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
