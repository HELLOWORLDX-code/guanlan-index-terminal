using System.Globalization;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using GuanlanDesktop.Models;

namespace GuanlanDesktop.Services;

/// <summary>
/// Reads a deliberately narrow, immutable local catalog snapshot.
/// 
/// Trust is two-layered: the app-shipped anchor pins the manifest hash, then the manifest pins the
/// snapshot hash. An empty anchor is an intentional default-deny configuration. This reader never
/// opens a database, starts a worker, reads credentials, enumerates directories, or makes network calls.
/// </summary>
public sealed class LocalCatalogSnapshotReader
{
    public const string SnapshotDirectoryEnvironmentVariable = "GUANLAN_LOCAL_SNAPSHOT_DIR";
    public const string TrustAnchorRelativePath = "Configuration\\local-snapshot-trust-anchor.json";
    public const string DefaultSnapshotRelativeDirectory = "Configuration\\catalog_snapshot";

    private const string TrustAnchorSchema = "guanlan.desktop-snapshot-trust-anchor.v1";
    private const string ManifestSchema = "guanlan.desktop-local-snapshot-manifest.v1";
    private const string SnapshotSchema = "guanlan.desktop-catalog-snapshot.v1";
    private const string ManifestFileName = "snapshot-manifest.json";
    private const int MaximumManifestBytes = 64 * 1024;
    private const int MaximumSnapshotBytes = 2 * 1024 * 1024;
    private const int MaximumCatalogEntries = 300;

    // Preserve the provider identity suffix for legacy catalog entries where the numeric stem alone
    // would collide across markets (for example, .SH versus .CSI). This is still an identity-only
    // value and remains bounded well below the display-input limits.
    private static readonly Regex CanonicalIdPattern = new("^[A-Z0-9]{6,24}$", RegexOptions.CultureInvariant | RegexOptions.Compiled);
    private static readonly HashSet<string> AllowedMonitoringStates = new(StringComparer.Ordinal)
    {
        "not_configured", "waiting", "delayed", "restricted", "exception",
    };
    private static readonly HashSet<string> AllowedValuationStates = new(StringComparer.Ordinal)
    {
        "not_open", "pending_validation", "restricted",
    };
    private static readonly HashSet<string> AllowedSourceStates = new(StringComparer.Ordinal)
    {
        "not_configured", "pending", "restricted", "exception",
    };
    private static readonly IReadOnlyDictionary<string, string> MonitoringTextByState = new Dictionary<string, string>(StringComparer.Ordinal)
    {
        ["not_configured"] = "未配置",
        ["waiting"] = "等待校验",
        ["delayed"] = "更新延迟",
        ["restricted"] = "受限",
        ["exception"] = "数据异常",
    };
    private static readonly IReadOnlyDictionary<string, string> ValuationTextByState = new Dictionary<string, string>(StringComparer.Ordinal)
    {
        ["not_open"] = "未开放",
        ["pending_validation"] = "待校验",
        ["restricted"] = "受限",
    };
    private static readonly IReadOnlyDictionary<string, string> SourceTextByState = new Dictionary<string, string>(StringComparer.Ordinal)
    {
        ["not_configured"] = "未配置",
        ["pending"] = "待校验",
        ["restricted"] = "受限",
        ["exception"] = "数据异常",
    };
    private static readonly IReadOnlyDictionary<string, string> ReasonTextByCode = new Dictionary<string, string>(StringComparer.Ordinal)
    {
        ["catalog_only"] = "仅目录可用",
        ["source_validation_pending"] = "等待来源与口径校验",
        ["formal_valuation_disabled"] = "正式估值未开放",
        ["monitoring_not_enabled"] = "更新任务未启用",
        ["local_snapshot_restricted"] = "本地目录受限",
        ["historical_monitoring_audit_pending"] = "历史目录待审计",
        ["historical_data_retained_audit_pending"] = "历史记录已保留，待审计",
        ["historical_pe_pb_retained_audit_pending"] = "PE/PB 历史基础指标已保留，待口径审计",
        ["hard_rejected_930903_variant"] = "身份永久禁配：不得作为中证红利的别名、替代或研究对象",
    };

    /// <summary>
    /// Reads only when both a configured local directory and an application-shipped trust anchor exist.
    /// The environment variable is a location selector, never a trust decision.
    /// </summary>
    public LocalCatalogSnapshotResult ReadConfiguredSnapshot()
    {
        var snapshotDirectory = Environment.GetEnvironmentVariable(SnapshotDirectoryEnvironmentVariable);
        if (string.IsNullOrWhiteSpace(snapshotDirectory))
        {
            snapshotDirectory = Path.Combine(AppContext.BaseDirectory, DefaultSnapshotRelativeDirectory);
        }

        var trustAnchorPath = Path.Combine(AppContext.BaseDirectory, TrustAnchorRelativePath);
        return Read(snapshotDirectory, trustAnchorPath);
    }

    /// <summary>
    /// Purely local read entrypoint, public for isolated deterministic tests.
    /// It returns a fixed safe message for every malformed, stale, mismatched, or untrusted input.
    /// </summary>
    public LocalCatalogSnapshotResult Read(string snapshotDirectory, string trustAnchorPath)
    {
        try
        {
            if (string.IsNullOrWhiteSpace(snapshotDirectory) || string.IsNullOrWhiteSpace(trustAnchorPath))
            {
                return LocalCatalogSnapshotResult.Unconfigured();
            }

            var directory = Path.GetFullPath(snapshotDirectory);
            if (!IsExistingDirectoryWithoutReparsePoints(directory))
            {
                return LocalCatalogSnapshotResult.Restricted();
            }

            var trustAnchor = ReadTrustAnchor(trustAnchorPath);
            if (trustAnchor is null)
            {
                return LocalCatalogSnapshotResult.Restricted();
            }

            if (trustAnchor.ManifestSha256 is null)
            {
                return LocalCatalogSnapshotResult.Unconfigured();
            }

            var manifestPath = ResolveSafeChildPath(directory, ManifestFileName);
            var manifestBytes = manifestPath is null ? null : ReadRegularFileBytes(manifestPath, MaximumManifestBytes);
            if (manifestBytes is null || !HashMatches(manifestBytes, trustAnchor.ManifestSha256))
            {
                return LocalCatalogSnapshotResult.Restricted();
            }

            var manifest = ReadManifest(manifestBytes);
            if (manifest is null)
            {
                return LocalCatalogSnapshotResult.Restricted();
            }

            var snapshotPath = ResolveSafeChildPath(directory, manifest.SnapshotFile);
            var snapshotBytes = snapshotPath is null ? null : ReadRegularFileBytes(snapshotPath, MaximumSnapshotBytes);
            if (snapshotBytes is null || !HashMatches(snapshotBytes, manifest.SnapshotSha256))
            {
                return LocalCatalogSnapshotResult.Restricted();
            }

            var result = ReadSnapshot(snapshotBytes, manifest.EntryCount);
            // Expiry is a distinct, safe recovery reason only after the entire
            // chain and catalogue content have passed integrity validation.
            if (!result.IsVerifiedRestrictedCatalog) return result;
            return manifest.ExpiresAt <= DateTimeOffset.UtcNow
                ? LocalCatalogSnapshotResult.Expired(manifest.ExpiresAt)
                : result with { CacheExpiresAt = manifest.ExpiresAt };
        }
        catch (Exception exception) when (exception is IOException or UnauthorizedAccessException or JsonException or ArgumentException or FormatException)
        {
            return LocalCatalogSnapshotResult.Restricted();
        }
    }

    private static TrustAnchor? ReadTrustAnchor(string trustAnchorPath)
    {
        var trustAnchorBytes = ReadRegularFileBytes(trustAnchorPath, MaximumManifestBytes);
        if (trustAnchorBytes is null)
        {
            return null;
        }

        using var document = ParseUtf8Json(trustAnchorBytes);
        var root = document.RootElement;
        if (!HasExactString(root, "schema", TrustAnchorSchema) || !TryGetString(root, "manifestSha256", out var rawHash))
        {
            return null;
        }

        // Empty hash is the explicit shipped default-deny state; it is not a valid trust decision.
        return string.IsNullOrWhiteSpace(rawHash)
            ? new TrustAnchor(null)
            : IsSha256(rawHash) ? new TrustAnchor(rawHash) : null;
    }

    private static SnapshotManifest? ReadManifest(ReadOnlyMemory<byte> manifestBytes)
    {
        using var document = ParseUtf8Json(manifestBytes);
        var root = document.RootElement;
        if (!HasExactString(root, "schema", ManifestSchema)
            || !TryGetString(root, "snapshotFile", out var snapshotFile)
            || !TryGetString(root, "snapshotSha256", out var snapshotSha256)
            || !TryGetString(root, "createdAt", out var createdAtText)
            || !TryGetString(root, "expiresAt", out var expiresAtText)
            || !root.TryGetProperty("entryCount", out var entryCountElement)
            || !entryCountElement.TryGetInt32(out var entryCount)
            || !IsSafeJsonFileName(snapshotFile)
            || !IsSha256(snapshotSha256)
            || entryCount is <= 0 or > MaximumCatalogEntries
            || !DateTimeOffset.TryParse(createdAtText, CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out var createdAt)
            || !DateTimeOffset.TryParse(expiresAtText, CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out var expiresAt)
            || createdAt > expiresAt
            || createdAt > DateTimeOffset.UtcNow)
        {
            return null;
        }

        return new SnapshotManifest(snapshotFile, snapshotSha256, entryCount, expiresAt);
    }

    private static LocalCatalogSnapshotResult ReadSnapshot(ReadOnlyMemory<byte> snapshotBytes, int expectedEntryCount)
    {
        using var document = ParseUtf8Json(snapshotBytes);
        var root = document.RootElement;
        if (!HasExactString(root, "schema", SnapshotSchema)
            || !root.TryGetProperty("catalog", out var catalog)
            || catalog.ValueKind != JsonValueKind.Array
            || catalog.GetArrayLength() != expectedEntryCount)
        {
            return LocalCatalogSnapshotResult.Restricted();
        }

        var entries = new List<LocalCatalogEntry>(expectedEntryCount);
        var identifiers = new HashSet<string>(StringComparer.Ordinal);
        foreach (var item in catalog.EnumerateArray())
        {
            if (!TryReadCatalogEntry(item, out var entry) || !identifiers.Add(entry.CanonicalId))
            {
                return LocalCatalogSnapshotResult.Restricted();
            }

            entries.Add(entry);
        }

        return entries.Count == 0
            ? LocalCatalogSnapshotResult.Restricted()
            : LocalCatalogSnapshotResult.Verified(entries);
    }

    private static bool TryReadCatalogEntry(JsonElement item, out LocalCatalogEntry entry)
    {
        entry = default!;
        if (item.ValueKind != JsonValueKind.Object
            || !TryGetString(item, "canonicalId", out var canonicalId)
            || !TryGetString(item, "displayName", out var displayName)
            || !TryGetString(item, "category", out var category)
            || !TryGetString(item, "monitoringState", out var monitoringState)
            || !TryGetString(item, "valuationState", out var valuationState)
            || !TryGetString(item, "sourceState", out var sourceState)
            || !TryGetString(item, "reasonCode", out var reasonCode)
            || !CanonicalIdPattern.IsMatch(canonicalId)
            || !IsShortDisplayText(displayName)
            || !IsShortDisplayText(category)
            || !AllowedMonitoringStates.Contains(monitoringState)
            || !AllowedValuationStates.Contains(valuationState)
            || !AllowedSourceStates.Contains(sourceState)
            || !ReasonTextByCode.TryGetValue(reasonCode, out var reasonText)
            || !MonitoringTextByState.TryGetValue(monitoringState, out var monitoringText)
            || !ValuationTextByState.TryGetValue(valuationState, out var valuationText)
            || !SourceTextByState.TryGetValue(sourceState, out var sourceText)
            || (canonicalId.Contains("930903", StringComparison.Ordinal)
                && (monitoringState != "restricted"
                    || valuationState != "restricted"
                    || sourceState != "restricted"
                    || reasonCode != "hard_rejected_930903_variant")))
        {
            return false;
        }

        entry = new LocalCatalogEntry(canonicalId, displayName, category, monitoringText, valuationText, sourceText, reasonText);
        return true;
    }

    private static bool HashMatches(ReadOnlySpan<byte> bytes, string expectedHash)
    {
        var actualHash = Convert.ToHexString(SHA256.HashData(bytes));
        return CryptographicOperations.FixedTimeEquals(
            Encoding.ASCII.GetBytes(actualHash),
            Encoding.ASCII.GetBytes(expectedHash.ToUpperInvariant()));
    }

    /// <summary>
    /// Reads one regular file into a bounded byte array. The bytes returned here are the only bytes
    /// used for both digest validation and JSON parsing, so a second open cannot change what was checked.
    /// Reparse points are rejected for the file and every existing parent directory before opening.
    /// </summary>
    private static byte[]? ReadRegularFileBytes(string path, int maximumBytes)
    {
        if (!IsExistingFileWithoutReparsePoints(path))
        {
            return null;
        }

        try
        {
            // Do not allow a concurrent writer or deleter while the bounded payload is being copied.
            using var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read, 4096, FileOptions.SequentialScan);
            if (stream.Length <= 0 || stream.Length > maximumBytes)
            {
                return null;
            }

            var bytes = GC.AllocateUninitializedArray<byte>((int)stream.Length);
            var offset = 0;
            while (offset < bytes.Length)
            {
                var read = stream.Read(bytes, offset, bytes.Length - offset);
                if (read == 0)
                {
                    return null;
                }

                offset += read;
            }

            return stream.ReadByte() == -1 ? bytes : null;
        }
        catch (Exception exception) when (exception is IOException or UnauthorizedAccessException or ArgumentException or NotSupportedException)
        {
            return null;
        }
    }

    private static JsonDocument ParseUtf8Json(ReadOnlyMemory<byte> bytes)
    {
        // Hashing always covers the complete original file, including a BOM. JSON parsing uses the
        // same in-memory byte buffer, with only the optional UTF-8 preamble excluded for the parser.
        // There is no second open or text round-trip between integrity verification and parsing.
        var jsonBytes = bytes.Length >= 3
            && bytes.Span[0] == 0xEF
            && bytes.Span[1] == 0xBB
            && bytes.Span[2] == 0xBF
            ? bytes[3..]
            : bytes;

        return JsonDocument.Parse(jsonBytes);
    }

    private static string? ResolveSafeChildPath(string rootDirectory, string fileName)
    {
        if (!IsSafeJsonFileName(fileName))
        {
            return null;
        }

        var root = Path.GetFullPath(rootDirectory);
        var candidate = Path.GetFullPath(Path.Combine(root, fileName));
        var relative = Path.GetRelativePath(root, candidate);
        return !Path.IsPathRooted(relative)
            && !string.Equals(relative, "..", StringComparison.Ordinal)
            && !relative.StartsWith($"..{Path.DirectorySeparatorChar}", StringComparison.Ordinal)
            ? candidate
            : null;
    }

    private static bool IsExistingDirectoryWithoutReparsePoints(string path)
    {
        try
        {
            var fullPath = Path.GetFullPath(path);
            return Directory.Exists(fullPath) && !HasReparsePointInPath(fullPath, includeLeaf: true);
        }
        catch (Exception exception) when (exception is IOException or UnauthorizedAccessException or ArgumentException or NotSupportedException)
        {
            return false;
        }
    }

    private static bool IsExistingFileWithoutReparsePoints(string path)
    {
        try
        {
            var fullPath = Path.GetFullPath(path);
            return File.Exists(fullPath) && !HasReparsePointInPath(fullPath, includeLeaf: true);
        }
        catch (Exception exception) when (exception is IOException or UnauthorizedAccessException or ArgumentException or NotSupportedException)
        {
            return false;
        }
    }

    private static bool HasReparsePointInPath(string fullPath, bool includeLeaf)
    {
        var currentPath = includeLeaf
            ? fullPath
            : Path.GetDirectoryName(fullPath) ?? throw new ArgumentException("Path has no parent directory.", nameof(fullPath));

        while (true)
        {
            if ((File.GetAttributes(currentPath) & FileAttributes.ReparsePoint) != 0)
            {
                return true;
            }

            var parent = Directory.GetParent(currentPath);
            if (parent is null)
            {
                return false;
            }

            currentPath = parent.FullName;
        }
    }

    private static bool IsSafeJsonFileName(string value) =>
        !string.IsNullOrWhiteSpace(value)
        && value.Length <= 96
        && string.Equals(value, Path.GetFileName(value), StringComparison.Ordinal)
        && value.EndsWith(".json", StringComparison.OrdinalIgnoreCase)
        && !value.Contains("..", StringComparison.Ordinal);

    private static bool IsSha256(string value) => value.Length == 64 && value.All(static character =>
        character is >= '0' and <= '9' or >= 'a' and <= 'f' or >= 'A' and <= 'F');

    private static bool IsShortDisplayText(string value) =>
        !string.IsNullOrWhiteSpace(value)
        && value.Length <= 48
        && value.All(static character => !char.IsControl(character));

    private static bool HasExactString(JsonElement element, string name, string expected) =>
        TryGetString(element, name, out var actual) && string.Equals(actual, expected, StringComparison.Ordinal);

    private static bool TryGetString(JsonElement element, string name, out string value)
    {
        value = string.Empty;
        return element.TryGetProperty(name, out var property)
            && property.ValueKind == JsonValueKind.String
            && (value = property.GetString() ?? string.Empty) is not null;
    }

    private sealed record TrustAnchor(string? ManifestSha256);
    private sealed record SnapshotManifest(string SnapshotFile, string SnapshotSha256, int EntryCount, DateTimeOffset ExpiresAt);
}
