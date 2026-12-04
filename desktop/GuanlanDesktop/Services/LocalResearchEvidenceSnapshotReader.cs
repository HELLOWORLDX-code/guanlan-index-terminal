using System.Globalization;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using GuanlanDesktop.Models;

namespace GuanlanDesktop.Services;

/// <summary>
/// Reads a DPAPI/HMAC-authenticated local evidence envelope. The reader never
/// opens SQLite, a provider response, a credential store or the network. A
/// missing envelope is normal while product and constituent ingestion has not
/// yet been licensed and audited; malformed input is always fail-closed.
/// </summary>
public sealed class LocalResearchEvidenceSnapshotReader
{
    public const string DefaultSnapshotDirectory = @"E:\观澜指数估值软件\guanlan\runtime\desktop_research_evidence";
    private const string KeyFileName = "research-evidence-key.dpapi.json";
    private const string EnvelopeFileName = "research-evidence.envelope.json";
    private const string KeySchema = "guanlan.desktop-research-evidence-key.v1";
    private const string EnvelopeSchema = "guanlan.desktop-research-evidence-envelope.v1";
    private const string PayloadSchema = "guanlan.desktop-research-evidence.v2";
    private const int MaximumKeyBytes = 16 * 1024;
    private const int MaximumEnvelopeBytes = 2 * 1024 * 1024;
    private static readonly Regex CanonicalIdPattern = new("^[A-Z0-9]{6,24}$", RegexOptions.CultureInvariant | RegexOptions.Compiled);
    private static readonly Regex TradeDatePattern = new("^[0-9]{8}$", RegexOptions.CultureInvariant | RegexOptions.Compiled);
    private static readonly Regex StockCodePattern = new("^[A-Z0-9]{1,24}$", RegexOptions.CultureInvariant | RegexOptions.Compiled);
    private static readonly TimeZoneInfo ChinaStandardTime = TimeZoneInfo.FindSystemTimeZoneById("China Standard Time");

    public LocalResearchEvidenceSnapshot ReadConfiguredSnapshot(IReadOnlySet<string> allowedCanonicalIds) =>
        Read(DefaultSnapshotDirectory, allowedCanonicalIds);

    public LocalResearchEvidenceSnapshot Read(string directory, IReadOnlySet<string> allowedCanonicalIds)
    {
        try
        {
            var allowed = NormalizeAllowedIds(allowedCanonicalIds);
            if (allowed.Count == 0) return LocalResearchEvidenceSnapshot.Restricted();
            if (string.IsNullOrWhiteSpace(directory) || !IsExistingDirectoryWithoutReparsePoints(directory)) return LocalResearchEvidenceSnapshot.Unavailable();
            var root = Path.GetFullPath(directory);
            var keyBytes = ReadRegularFileBytes(ResolveChild(root, KeyFileName), MaximumKeyBytes);
            var envelopeBytes = ReadRegularFileBytes(ResolveChild(root, EnvelopeFileName), MaximumEnvelopeBytes);
            if (keyBytes is null || envelopeBytes is null || !TryReadKey(keyBytes, out var key)) return LocalResearchEvidenceSnapshot.Restricted();
            return TryReadEnvelope(envelopeBytes, key, allowed, out var result)
                ? result
                : LocalResearchEvidenceSnapshot.Restricted();
        }
        catch (Exception exception) when (exception is IOException or UnauthorizedAccessException or JsonException or ArgumentException or CryptographicException or FormatException)
        {
            return LocalResearchEvidenceSnapshot.Restricted();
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

    private static bool TryReadEnvelope(byte[] bytes, byte[] key, IReadOnlySet<string> allowedIds, out LocalResearchEvidenceSnapshot result)
    {
        result = LocalResearchEvidenceSnapshot.Restricted();
        using var envelopeDocument = ParseUtf8Json(bytes);
        var envelope = envelopeDocument.RootElement;
        if (!HasExactKeys(envelope, "schema", "payloadBase64", "payloadSha256", "hmacSha256")
            || !HasExactString(envelope, "schema", EnvelopeSchema)
            || !TryGetString(envelope, "payloadBase64", out var encodedPayload)
            || !TryGetString(envelope, "payloadSha256", out var expectedPayloadHash)
            || !TryGetString(envelope, "hmacSha256", out var expectedHmac)
            || !IsHexDigest(expectedPayloadHash) || !IsHexDigest(expectedHmac)) return false;
        byte[] payload;
        try { payload = Convert.FromBase64String(encodedPayload); }
        catch (FormatException) { return false; }
        if (payload.Length is 0 or > MaximumEnvelopeBytes
            || !FixedTimeHexMatches(SHA256.HashData(payload), expectedPayloadHash)
            || !FixedTimeHexMatches(HMACSHA256.HashData(key, payload), expectedHmac)) return false;

        using var payloadDocument = ParseUtf8Json(payload);
        var body = payloadDocument.RootElement;
        if (!HasExactKeys(body, "schema", "generatedAt", "expiresAt", "products", "constituents", "constituentSearch")
            || !HasExactString(body, "schema", PayloadSchema)
            || !TryGetString(body, "generatedAt", out var generatedText)
            || !TryGetString(body, "expiresAt", out var expiresText)
            || !DateTimeOffset.TryParse(generatedText, CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out var generatedAt)
            || !DateTimeOffset.TryParse(expiresText, CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out var expiresAt)
            || generatedAt > DateTimeOffset.UtcNow.AddMinutes(5)
            || generatedAt >= expiresAt
            || expiresAt <= DateTimeOffset.UtcNow
            || expiresAt - generatedAt > TimeSpan.FromDays(31)
            || !body.TryGetProperty("products", out var productsElement)
            || !body.TryGetProperty("constituents", out var constituentsElement)
            || !body.TryGetProperty("constituentSearch", out var constituentSearchElement)
            || productsElement.ValueKind != JsonValueKind.Array
            || constituentsElement.ValueKind != JsonValueKind.Array
            || constituentSearchElement.ValueKind != JsonValueKind.Array
            || productsElement.GetArrayLength() > 299
            || constituentsElement.GetArrayLength() > 299
            || constituentSearchElement.GetArrayLength() > 10_000) return false;

        var products = new Dictionary<string, LocalProductMappingCoverage>(StringComparer.Ordinal);
        foreach (var item in productsElement.EnumerateArray())
        {
            if (!TryReadProduct(item, allowedIds, out var product) || !products.TryAdd(product.CanonicalId, product)) return false;
        }
        var constituents = new Dictionary<string, LocalConstituentCoverage>(StringComparer.Ordinal);
        foreach (var item in constituentsElement.EnumerateArray())
        {
            if (!TryReadConstituent(item, allowedIds, out var constituent) || !constituents.TryAdd(constituent.CanonicalId, constituent)) return false;
        }
        var constituentSearchEntries = new List<LocalConstituentSearchEntry>();
        var searchKeys = new HashSet<string>(StringComparer.Ordinal);
        foreach (var item in constituentSearchElement.EnumerateArray())
        {
            if (!TryReadConstituentSearchEntry(item, allowedIds, out var entry)
                || !searchKeys.Add($"{entry.CanonicalId}|{entry.AsOfDate}|{entry.StockCode}")) return false;
            constituentSearchEntries.Add(entry);
        }
        if (!ValidateConstituentSearchCoverage(constituents, constituentSearchEntries)) return false;
        result = LocalResearchEvidenceSnapshot.Verified(products, constituents, constituentSearchEntries);
        return true;
    }

    private static bool TryReadProduct(JsonElement item, IReadOnlySet<string> allowedIds, out LocalProductMappingCoverage product)
    {
        product = default!;
        if (!HasExactKeys(item, "canonicalId", "asOfDate", "evidenceState", "etfCount", "offExchangeFundCount")
            || !TryGetString(item, "canonicalId", out var id)
            || !TryGetString(item, "asOfDate", out var asOfDate)
            || !HasExactString(item, "evidenceState", "verified")
            || !item.TryGetProperty("etfCount", out var etfElement) || !etfElement.TryGetInt32(out var etfCount)
            || !item.TryGetProperty("offExchangeFundCount", out var fundElement) || !fundElement.TryGetInt32(out var fundCount)
            || !IsAllowedIdentity(id, allowedIds) || !IsCurrentOrPastChinaTradeDate(asOfDate)
            || etfCount is < 1 or > 100 || fundCount is < 1 or > 100) return false;
        product = new LocalProductMappingCoverage(id, asOfDate, etfCount, fundCount);
        return true;
    }

    private static bool TryReadConstituent(JsonElement item, IReadOnlySet<string> allowedIds, out LocalConstituentCoverage constituent)
    {
        constituent = default!;
        if (!HasExactKeys(item, "canonicalId", "asOfDate", "evidenceState", "constituentCount", "industryCount")
            || !TryGetString(item, "canonicalId", out var id)
            || !TryGetString(item, "asOfDate", out var asOfDate)
            || !HasExactString(item, "evidenceState", "verified")
            || !item.TryGetProperty("constituentCount", out var constituentElement) || !constituentElement.TryGetInt32(out var constituentCount)
            || !item.TryGetProperty("industryCount", out var industryElement) || !industryElement.TryGetInt32(out var industryCount)
            || !IsAllowedIdentity(id, allowedIds) || !IsCurrentOrPastChinaTradeDate(asOfDate)
            || constituentCount is < 1 or > 10_000 || industryCount is < 1 or > 300 || industryCount > constituentCount) return false;
        constituent = new LocalConstituentCoverage(id, asOfDate, constituentCount, industryCount);
        return true;
    }

    private static bool TryReadConstituentSearchEntry(JsonElement item, IReadOnlySet<string> allowedIds, out LocalConstituentSearchEntry entry)
    {
        entry = default!;
        if (!HasExactKeys(item, "canonicalId", "asOfDate", "stockCode", "stockName", "industry")
            || !TryGetString(item, "canonicalId", out var id)
            || !TryGetString(item, "asOfDate", out var asOfDate)
            || !TryGetString(item, "stockCode", out var stockCode)
            || !TryGetString(item, "stockName", out var stockName)
            || !TryGetString(item, "industry", out var industry)
            || !IsAllowedIdentity(id, allowedIds)
            || !IsCurrentOrPastChinaTradeDate(asOfDate)
            || !StockCodePattern.IsMatch(stockCode)
            || !IsSafePresentationText(stockName, 128)
            || !IsSafePresentationText(industry, 64)) return false;
        entry = new LocalConstituentSearchEntry(id, asOfDate, stockCode, stockName, industry);
        return true;
    }

    private static bool ValidateConstituentSearchCoverage(
        IReadOnlyDictionary<string, LocalConstituentCoverage> coverage,
        IReadOnlyList<LocalConstituentSearchEntry> entries)
    {
        var grouped = entries.GroupBy(entry => entry.CanonicalId, StringComparer.Ordinal);
        foreach (var group in grouped)
        {
            if (!coverage.TryGetValue(group.Key, out var constituent)
                || group.Count() != constituent.ConstituentCount
                || group.Any(entry => !string.Equals(entry.AsOfDate, constituent.AsOfDate, StringComparison.Ordinal))) return false;
        }
        return coverage.All(pair => entries.Count(entry => string.Equals(entry.CanonicalId, pair.Key, StringComparison.Ordinal)) == pair.Value.ConstituentCount);
    }

    private static IReadOnlySet<string> NormalizeAllowedIds(IReadOnlySet<string> allowedIds)
    {
        if (allowedIds.Count is 0 or > 299) return new HashSet<string>(StringComparer.Ordinal);
        var normalized = new HashSet<string>(StringComparer.Ordinal);
        foreach (var id in allowedIds)
        {
            if (!IsAllowedIdentity(id, allowedIds) || !normalized.Add(id)) return new HashSet<string>(StringComparer.Ordinal);
        }
        return normalized;
    }

    private static bool IsAllowedIdentity(string id, IReadOnlySet<string> allowedIds) =>
        !string.IsNullOrWhiteSpace(id)
        && CanonicalIdPattern.IsMatch(id)
        && !id.Contains("930903", StringComparison.Ordinal)
        && allowedIds.Contains(id);

    private static bool IsSafePresentationText(string value, int maximum) =>
        !string.IsNullOrWhiteSpace(value)
        && value.Length <= maximum
        && value.All(character => !char.IsControl(character));

    private static bool IsCurrentOrPastChinaTradeDate(string value)
    {
        if (!TradeDatePattern.IsMatch(value) || !DateOnly.TryParseExact(value, "yyyyMMdd", CultureInfo.InvariantCulture, DateTimeStyles.None, out var date)) return false;
        var today = DateOnly.FromDateTime(TimeZoneInfo.ConvertTime(DateTimeOffset.UtcNow, ChinaStandardTime).Date);
        return date <= today;
    }

    private static string? ResolveChild(string root, string fileName)
    {
        var candidate = Path.GetFullPath(Path.Combine(root, fileName));
        var relative = Path.GetRelativePath(root, candidate);
        return !Path.IsPathRooted(relative) && !relative.StartsWith("..", StringComparison.Ordinal) ? candidate : null;
    }

    private static byte[]? ReadRegularFileBytes(string? path, int maximumBytes)
    {
        if (path is null || !IsExistingFileWithoutReparsePoints(path)) return null;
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
    private static bool IsHexDigest(string value) => value.Length == 64 && value.All(character => character is >= '0' and <= '9' or >= 'a' and <= 'f' or >= 'A' and <= 'F');
    private static bool FixedTimeHexMatches(byte[] actual, string expected) => CryptographicOperations.FixedTimeEquals(Encoding.ASCII.GetBytes(Convert.ToHexString(actual)), Encoding.ASCII.GetBytes(expected.ToUpperInvariant()));
}
