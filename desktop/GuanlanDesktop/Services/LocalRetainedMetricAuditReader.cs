using System.Globalization;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using GuanlanDesktop.Models;

namespace GuanlanDesktop.Services;

/// <summary>
/// Reads the hash-anchored, value-free retained-metric audit projection. The
/// desktop never opens runtime SQLite and cannot turn an audit row into a
/// formal valuation input.
/// </summary>
public sealed class LocalRetainedMetricAuditReader
{
    private const string DirectoryRelativePath = "Configuration\\retained_metric_audit";
    private const string AnchorRelativePath = "Configuration\\local-retained-metric-audit-trust-anchor.json";
    private const string AnchorSchema = "guanlan.retained-metric-evidence-audit-trust-anchor.v1";
    private const string ManifestSchema = "guanlan.retained-metric-evidence-audit-manifest.v1";
    private const string SnapshotSchema = "guanlan.retained-metric-evidence-audit.v1";
    private const string ManifestFile = "retained-metric-audit-manifest.json";
    private const string SnapshotFile = "retained-metric-audit.snapshot.json";
    private static readonly Regex IdPattern = new("^[A-Z0-9]{3,32}$", RegexOptions.Compiled | RegexOptions.CultureInvariant);
    private static readonly Regex DatePattern = new("^[0-9]{8}$", RegexOptions.Compiled | RegexOptions.CultureInvariant);
    private static readonly IReadOnlySet<string> Fields = new HashSet<string>(StringComparer.Ordinal)
    { "PE", "PB", "DY", "ROE", "PS", "盈利收益率" };
    private static readonly IReadOnlySet<string> Gates = new HashSet<string>(StringComparer.Ordinal)
    {
        "definition_shape_not_stable", "unit_not_mapped_to_controlled_definition",
        "price_variant_not_verified", "latest_receipt_missing", "latest_receipt_incomplete",
        "per_row_receipt_digest_not_available",
    };
    private static readonly TimeZoneInfo ChinaStandardTime = TimeZoneInfo.FindSystemTimeZoneById("China Standard Time");

    public LocalRetainedMetricAuditSnapshot ReadConfiguredSnapshot(IReadOnlySet<string> allowedIds) => Read(
        Path.Combine(AppContext.BaseDirectory, DirectoryRelativePath),
        Path.Combine(AppContext.BaseDirectory, AnchorRelativePath),
        allowedIds);

    public LocalRetainedMetricAuditSnapshot Read(string directoryPath, string anchorPath, IReadOnlySet<string> allowedIds)
    {
        try
        {
            if (allowedIds.Count == 0 || allowedIds.Any(Prohibited)) return Restricted("保留字段审计允许身份集无效。");
            var directory = Path.GetFullPath(directoryPath);
            if (!Directory.Exists(directory) || HasReparsePoint(directory)) return Restricted("保留字段审计目录不可用。");
            var anchor = ReadBytes(anchorPath, 64 * 1024);
            if (anchor is null) return Restricted("保留字段审计信任锚不可用。");
            using var anchorDocument = JsonDocument.Parse(WithoutBom(anchor));
            if (!ExactKeys(anchorDocument.RootElement, "schema", "manifestSha256") || !Exact(anchorDocument.RootElement, "schema", AnchorSchema) || !StringValue(anchorDocument.RootElement, "manifestSha256", out var manifestHash) || !Sha(manifestHash)) return Restricted("保留字段审计信任锚格式无效。");
            var manifest = ReadBytes(Path.Combine(directory, ManifestFile), 64 * 1024);
            if (manifest is null || !Matches(manifest, manifestHash)) return Restricted("保留字段审计清单未通过哈希校验。");
            using var manifestDocument = JsonDocument.Parse(WithoutBom(manifest));
            var root = manifestDocument.RootElement;
            if (!ExactKeys(root, "schema", "snapshotFile", "snapshotSha256", "createdAt", "expiresAt", "entryCount") || !Exact(root, "schema", ManifestSchema) || !Exact(root, "snapshotFile", SnapshotFile) || !StringValue(root, "snapshotSha256", out var snapshotHash) || !Sha(snapshotHash) || !StringValue(root, "createdAt", out var created) || !StringValue(root, "expiresAt", out var expires) || !DateTimeOffset.TryParse(created, CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out var createdAt) || !DateTimeOffset.TryParse(expires, CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out var expiresAt) || createdAt > DateTimeOffset.UtcNow.AddMinutes(5) || createdAt >= expiresAt || expiresAt <= DateTimeOffset.UtcNow || !root.TryGetProperty("entryCount", out var count) || !count.TryGetInt32(out var entryCount) || entryCount is < 0 or > 10_000) return Restricted("保留字段审计清单格式或时效无效。");
            var snapshot = ReadBytes(Path.Combine(directory, SnapshotFile), 512 * 1024);
            return snapshot is null || !Matches(snapshot, snapshotHash)
                ? Restricted("保留字段审计摘要未通过哈希校验。")
                : Parse(snapshot, entryCount, allowedIds);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException or ArgumentException or FormatException)
        {
            return Restricted("保留字段审计读取失败。");
        }
    }

    private static LocalRetainedMetricAuditSnapshot Parse(byte[] bytes, int expectedCount, IReadOnlySet<string> allowedIds)
    {
        using var document = JsonDocument.Parse(WithoutBom(bytes));
        var root = document.RootElement;
        if (!ExactKeys(root, "schema", "generatedAt", "databaseSha256", "entryCount", "formalValuationState", "entries") || !Exact(root, "schema", SnapshotSchema) || !Exact(root, "formalValuationState", "restricted") || !StringValue(root, "generatedAt", out var generated) || !DateTimeOffset.TryParse(generated, CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out _) || !StringValue(root, "databaseSha256", out var databaseHash) || !Sha(databaseHash) || !root.TryGetProperty("entryCount", out var countJson) || !countJson.TryGetInt32(out var count) || count != expectedCount || !root.TryGetProperty("entries", out var items) || items.ValueKind != JsonValueKind.Array || items.GetArrayLength() != expectedCount) return Restricted("保留字段审计摘要结构无效。");
        var grouped = new Dictionary<string, List<LocalRetainedMetricAuditEntry>>(StringComparer.Ordinal);
        var uniqueness = new HashSet<string>(StringComparer.Ordinal);
        foreach (var item in items.EnumerateArray())
        {
            if (!ExactKeys(item, "canonicalId", "fieldName", "startDate", "endDate", "recordCount", "definitionShape", "unitState", "priceVariantState", "latestReceiptState", "definitionEvidenceEligible", "blockingGates") || !StringValue(item, "canonicalId", out var canonicalId) || !StringValue(item, "fieldName", out var field) || !StringValue(item, "startDate", out var start) || !StringValue(item, "endDate", out var end) || !item.TryGetProperty("recordCount", out var records) || !records.TryGetInt32(out var recordCount) || !StringValue(item, "definitionShape", out var shape) || !StringValue(item, "unitState", out var unit) || !StringValue(item, "priceVariantState", out var variant) || !StringValue(item, "latestReceiptState", out var receipt) || !item.TryGetProperty("definitionEvidenceEligible", out var eligible) || eligible.ValueKind != JsonValueKind.False || !item.TryGetProperty("blockingGates", out var gates) || gates.ValueKind != JsonValueKind.Array || !IdPattern.IsMatch(canonicalId) || !allowedIds.Contains(canonicalId) || Prohibited(canonicalId) || !Fields.Contains(field) || !ValidDate(start) || !ValidDate(end) || string.CompareOrdinal(start, end) > 0 || recordCount is < 1 or > 10_000_000 || shape is not ("stable" or "mixed") || unit is not ("controlled" or "unmapped") || variant is not ("controlled" or "unverified") || receipt is not ("missing" or "incomplete" or "candidate_only")) return Restricted("保留字段审计条目不符合受限合同。");
            var blocked = gates.EnumerateArray().Select(gate => gate.GetString() ?? string.Empty).ToArray();
            if (blocked.Length == 0 || blocked.Length > Gates.Count || blocked.Any(gate => !Gates.Contains(gate)) || blocked.Distinct(StringComparer.Ordinal).Count() != blocked.Length || !blocked.Contains("per_row_receipt_digest_not_available", StringComparer.Ordinal) || !uniqueness.Add($"{canonicalId}|{field}")) return Restricted("保留字段审计门禁不符合受限合同。");
            if (!grouped.TryGetValue(canonicalId, out var collection)) grouped[canonicalId] = collection = [];
            collection.Add(new LocalRetainedMetricAuditEntry(canonicalId, field, start, end, recordCount, shape, unit, variant, receipt, blocked));
        }
        return LocalRetainedMetricAuditSnapshot.Verified(grouped.ToDictionary(pair => pair.Key, pair => (IReadOnlyList<LocalRetainedMetricAuditEntry>)pair.Value.OrderBy(item => item.FieldName, StringComparer.Ordinal).ToArray(), StringComparer.Ordinal));
    }

    private static bool Prohibited(string id) => id.Contains("930903", StringComparison.Ordinal);
    private static LocalRetainedMetricAuditSnapshot Restricted(string status) => new(false, status, new Dictionary<string, IReadOnlyList<LocalRetainedMetricAuditEntry>>(StringComparer.Ordinal));
    private static byte[]? ReadBytes(string path, int max) { try { if (!File.Exists(path) || HasReparsePoint(Path.GetFullPath(path))) return null; using var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read, 4096, FileOptions.SequentialScan); if (stream.Length <= 0 || stream.Length > max) return null; var bytes = GC.AllocateUninitializedArray<byte>((int)stream.Length); var offset = 0; while (offset < bytes.Length) { var read = stream.Read(bytes, offset, bytes.Length - offset); if (read == 0) return null; offset += read; } return stream.ReadByte() == -1 ? bytes : null; } catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or ArgumentException) { return null; } }
    private static bool HasReparsePoint(string path) { for (var current = path; ; current = Directory.GetParent(current)?.FullName ?? string.Empty) { if ((File.GetAttributes(current) & FileAttributes.ReparsePoint) != 0) return true; if (Directory.GetParent(current) is null) return false; } }
    private static ReadOnlyMemory<byte> WithoutBom(byte[] bytes) => bytes.Length >= 3 && bytes[0] == 0xEF && bytes[1] == 0xBB && bytes[2] == 0xBF ? bytes.AsMemory(3) : bytes;
    private static bool Matches(byte[] bytes, string expected) => CryptographicOperations.FixedTimeEquals(Encoding.ASCII.GetBytes(Convert.ToHexString(SHA256.HashData(bytes))), Encoding.ASCII.GetBytes(expected));
    private static bool Sha(string value) => value.Length == 64 && value.All(character => character is >= '0' and <= '9' or >= 'A' and <= 'F' or >= 'a' and <= 'f');
    private static bool Exact(JsonElement element, string name, string expected) => StringValue(element, name, out var value) && value == expected;
    private static bool ExactKeys(JsonElement element, params string[] expected) => element.ValueKind == JsonValueKind.Object && element.EnumerateObject().Select(property => property.Name).OrderBy(name => name, StringComparer.Ordinal).SequenceEqual(expected.OrderBy(name => name, StringComparer.Ordinal), StringComparer.Ordinal);
    private static bool StringValue(JsonElement element, string name, out string value) { value = string.Empty; return element.TryGetProperty(name, out var property) && property.ValueKind == JsonValueKind.String && (value = property.GetString() ?? string.Empty) is not null; }
    private static bool ValidDate(string value) { if (!DatePattern.IsMatch(value)) return false; try { return DateOnly.ParseExact(value, "yyyyMMdd", CultureInfo.InvariantCulture) <= DateOnly.FromDateTime(TimeZoneInfo.ConvertTime(DateTimeOffset.UtcNow, ChinaStandardTime).Date); } catch (FormatException) { return false; } }
}
