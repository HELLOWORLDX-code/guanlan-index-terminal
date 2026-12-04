using System.Globalization;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using GuanlanDesktop.Models;

namespace GuanlanDesktop.Services;

/// <summary>
/// Reads only the application-shipped, hash-anchored basic-metric coverage envelope.
/// The desktop never opens runtime SQLite or turns retained fields into formal valuation.
/// </summary>
public sealed class LocalMetricCoverageSnapshotReader
{
    private const string DirectoryRelativePath = "Configuration\\metrics_coverage_snapshot";
    private const string AnchorRelativePath = "Configuration\\local-metrics-coverage-trust-anchor.json";
    private const string AnchorSchema = "guanlan.desktop-metrics-coverage-trust-anchor.v1";
    private const string ManifestSchema = "guanlan.desktop-metrics-coverage-manifest.v1";
    private const string SnapshotSchemaV1 = "guanlan.desktop-metrics-coverage-snapshot.v1";
    private const string SnapshotSchemaV2 = "guanlan.desktop-metrics-coverage-snapshot.v2";
    private const string ManifestFile = "metrics-coverage-manifest.json";
    private const string SnapshotFile = "metrics-coverage.snapshot.json";
    private static readonly Regex IdPattern = new("^[A-Z0-9]{3,32}$", RegexOptions.Compiled | RegexOptions.CultureInvariant);
    private static readonly Regex DatePattern = new("^[0-9]{8}$", RegexOptions.Compiled | RegexOptions.CultureInvariant);
    private static readonly IReadOnlyDictionary<string, string> RequiredUnitByField =
        new Dictionary<string, string>(StringComparer.Ordinal)
        {
            ["PE"] = "x", ["PB"] = "x", ["PS"] = "x", ["DY"] = "percent",
            ["盈利收益率"] = "percent", ["ROE"] = "percent", ["分红持续性"] = "descriptor",
            ["现金流"] = "currency", ["资本充足率"] = "percent", ["业务结构"] = "descriptor",
            ["营收增长"] = "percent", ["研发特征"] = "descriptor", ["盈利稳定性"] = "descriptor",
            ["盈利趋势"] = "descriptor", ["景气周期"] = "descriptor", ["产能周期"] = "descriptor",
            ["盈利变化"] = "descriptor", ["盈利中枢"] = "currency", ["资本开支"] = "currency",
            ["商品周期"] = "descriptor", ["因子定义"] = "descriptor", ["调仓规则"] = "descriptor",
            ["再平衡频率"] = "days", ["点时数据"] = "descriptor", ["盈利周期"] = "descriptor",
            ["低波因子有效性"] = "descriptor", ["盈利覆盖"] = "descriptor",
            ["汇率"] = "ratio", ["市场口径"] = "descriptor", ["价格区间"] = "ratio",
            ["供需"] = "descriptor", ["实际利率"] = "percent", ["库存"] = "units",
            ["收益率"] = "percent", ["久期"] = "years", ["信用利差"] = "bps", ["期限结构"] = "bps",
        };
    private static readonly IReadOnlySet<string> PriceVariantFields = new HashSet<string>(StringComparer.Ordinal)
    { "PE", "PB", "PS", "DY", "盈利收益率" };
    private static readonly Regex DefinitionIdPattern = new("^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$", RegexOptions.Compiled | RegexOptions.CultureInvariant);
    private static readonly TimeZoneInfo ChinaStandardTime = TimeZoneInfo.FindSystemTimeZoneById("China Standard Time");

    public LocalMetricCoverageSnapshot ReadConfiguredSnapshot() => Read(
        Path.Combine(AppContext.BaseDirectory, DirectoryRelativePath),
        Path.Combine(AppContext.BaseDirectory, AnchorRelativePath));

    public LocalMetricCoverageSnapshot Read(string directoryPath, string anchorPath)
    {
        try
        {
            var directory = Path.GetFullPath(directoryPath);
            if (!Directory.Exists(directory) || HasReparsePoint(directory)) return LocalMetricCoverageSnapshot.Restricted();
            var anchor = ReadBytes(anchorPath, 64 * 1024);
            if (anchor is null) return LocalMetricCoverageSnapshot.Restricted();
            using var anchorJson = JsonDocument.Parse(WithoutBom(anchor));
            if (!ExactKeys(anchorJson.RootElement, "schema", "manifestSha256") || !Exact(anchorJson.RootElement, "schema", AnchorSchema) || !StringValue(anchorJson.RootElement, "manifestSha256", out var manifestHash) || !Sha(manifestHash)) return LocalMetricCoverageSnapshot.Restricted();
            var manifest = ReadBytes(Path.Combine(directory, ManifestFile), 64 * 1024);
            if (manifest is null || !Matches(manifest, manifestHash)) return LocalMetricCoverageSnapshot.Restricted();
            using var manifestJson = JsonDocument.Parse(WithoutBom(manifest));
            var root = manifestJson.RootElement;
            if (!ExactKeys(root, "schema", "snapshotFile", "snapshotSha256", "createdAt", "expiresAt", "entryCount") || !Exact(root, "schema", ManifestSchema) || !Exact(root, "snapshotFile", SnapshotFile) || !StringValue(root, "snapshotSha256", out var snapshotHash) || !Sha(snapshotHash) || !StringValue(root, "createdAt", out var created) || !StringValue(root, "expiresAt", out var expires) || !DateTimeOffset.TryParse(created, CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out var createdAt) || !DateTimeOffset.TryParse(expires, CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out var expiresAt) || createdAt > DateTimeOffset.UtcNow.AddMinutes(5) || createdAt >= expiresAt || expiresAt <= DateTimeOffset.UtcNow || !root.TryGetProperty("entryCount", out var count) || !count.TryGetInt32(out var entryCount) || entryCount is < 0 or > 300) return LocalMetricCoverageSnapshot.Restricted();
            var snapshot = ReadBytes(Path.Combine(directory, SnapshotFile), 256 * 1024);
            return snapshot is null || !Matches(snapshot, snapshotHash) ? LocalMetricCoverageSnapshot.Restricted() : ParseSnapshot(snapshot, entryCount);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException or ArgumentException or FormatException)
        {
            return LocalMetricCoverageSnapshot.Restricted();
        }
    }

    private static LocalMetricCoverageSnapshot ParseSnapshot(byte[] bytes, int expectedCount)
    {
        using var document = JsonDocument.Parse(WithoutBom(bytes));
        var root = document.RootElement;
        if (!StringValue(root, "schema", out var schema)
            || (schema != SnapshotSchemaV1 && schema != SnapshotSchemaV2)
            || !ExactKeys(root, "schema", "entries")
            || !root.TryGetProperty("entries", out var array)
            || array.ValueKind != JsonValueKind.Array
            || array.GetArrayLength() != expectedCount) return LocalMetricCoverageSnapshot.Restricted();
        var entries = new Dictionary<string, LocalMetricCoverage>(StringComparer.Ordinal);
        foreach (var item in array.EnumerateArray())
        {
            var verifiedDefinitions = schema == SnapshotSchemaV2;
            if ((!verifiedDefinitions && (!ExactKeys(item, "canonicalId", "metricsState", "startDate", "endDate", "fieldNames", "recordCount") || !Exact(item, "metricsState", "retained_audit_pending")))
                || (verifiedDefinitions && (!ExactKeys(item, "canonicalId", "metricsState", "startDate", "endDate", "fieldNames", "recordCount", "fieldEvidence") || !Exact(item, "metricsState", "definition_receipt_verified")))
                || !StringValue(item, "canonicalId", out var id)
                || !StringValue(item, "startDate", out var start)
                || !StringValue(item, "endDate", out var end)
                || !item.TryGetProperty("fieldNames", out var fields)
                || fields.ValueKind != JsonValueKind.Array
                || !item.TryGetProperty("recordCount", out var recordCountJson)
                || !recordCountJson.TryGetInt32(out var recordCount)
                || !IdPattern.IsMatch(id)
                || !ValidDate(start)
                || !ValidDate(end)
                || string.CompareOrdinal(start, end) > 0
                || recordCount is < 1 or > 10_000_000) return LocalMetricCoverageSnapshot.Restricted();
            var names = fields.EnumerateArray().Select(field => field.GetString() ?? string.Empty).ToArray();
            if (names.Length < 1 || names.Length > RequiredUnitByField.Count
                || names.Any(field => !RequiredUnitByField.ContainsKey(field))
                || names.Distinct(StringComparer.Ordinal).Count() != names.Length) return LocalMetricCoverageSnapshot.Restricted();

            IReadOnlyDictionary<string, LocalMetricFieldEvidence> fieldEvidence =
                new Dictionary<string, LocalMetricFieldEvidence>(StringComparer.Ordinal);
            if (verifiedDefinitions
                && (!item.TryGetProperty("fieldEvidence", out var evidence)
                    || !TryReadPerFieldEvidence(evidence, names, start, end, out fieldEvidence))) return LocalMetricCoverageSnapshot.Restricted();

            var coverage = new LocalMetricCoverage(id, start, end, names.OrderBy(field => field, StringComparer.Ordinal).ToArray(), recordCount, verifiedDefinitions)
            {
                FieldEvidenceByName = fieldEvidence,
            };
            if (!entries.TryAdd(id, coverage)) return LocalMetricCoverageSnapshot.Restricted();
        }
        return LocalMetricCoverageSnapshot.Verified(entries);
    }

    /// <summary>
    /// V2 is deliberately strict: each visible field must carry its own local
    /// definition, unit, PR/TR applicability and receipt digest. This reader
    /// retains no values, tokens, URLs or raw source payloads.
    /// </summary>
    private static bool TryReadPerFieldEvidence(
        JsonElement evidence,
        IReadOnlyCollection<string> fields,
        string startDate,
        string endDate,
        out IReadOnlyDictionary<string, LocalMetricFieldEvidence> fieldEvidence)
    {
        fieldEvidence = new Dictionary<string, LocalMetricFieldEvidence>(StringComparer.Ordinal);
        if (evidence.ValueKind != JsonValueKind.Array || evidence.GetArrayLength() != fields.Count) return false;
        var observed = new HashSet<string>(StringComparer.Ordinal);
        var result = new Dictionary<string, LocalMetricFieldEvidence>(StringComparer.Ordinal);
        foreach (var item in evidence.EnumerateArray())
        {
            if (!ExactKeys(item, "fieldName", "definitionId", "unit", "priceVariant", "sourceTier", "sourceReceiptDigest", "observedDate")
                || !StringValue(item, "fieldName", out var field)
                || !StringValue(item, "definitionId", out var definitionId)
                || !StringValue(item, "unit", out var unit)
                || !StringValue(item, "priceVariant", out var variant)
                || !StringValue(item, "sourceTier", out var tier)
                || !StringValue(item, "sourceReceiptDigest", out var receipt)
                || !StringValue(item, "observedDate", out var observedDate)
                || !fields.Contains(field, StringComparer.Ordinal)
                || !DefinitionIdPattern.IsMatch(definitionId)
                || !RequiredUnitByField.TryGetValue(field, out var expectedUnit)
                || unit != expectedUnit
                || !Sha(receipt)
                || !ValidDate(observedDate)
                || string.CompareOrdinal(observedDate, startDate) < 0
                || string.CompareOrdinal(observedDate, endDate) > 0
                || (PriceVariantFields.Contains(field) && variant is not ("PR" or "TR"))
                || (!PriceVariantFields.Contains(field) && variant != "not_applicable")
                || tier is not ("official" or "trusted_supplement")
                || !observed.Add(field)) return false;

            result.Add(field, new LocalMetricFieldEvidence(
                field,
                definitionId,
                unit,
                variant,
                tier,
                receipt,
                observedDate));
        }
        if (!observed.SetEquals(fields)) return false;
        fieldEvidence = result;
        return true;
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
