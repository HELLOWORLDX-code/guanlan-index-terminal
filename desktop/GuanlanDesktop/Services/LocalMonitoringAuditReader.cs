using System.Globalization;
using System.Text.Json;
using System.Text.RegularExpressions;
using GuanlanDesktop.Models;

namespace GuanlanDesktop.Services;

/// <summary>
/// Reads only the fixed, non-sensitive output of the scheduled first-five audit. This reader
/// never opens the runtime database, source receipts, a credential vault, provider responses,
/// or the network. Any malformed, future-dated, reparse-point, or unknown-shape record is denied.
/// </summary>
public sealed class LocalMonitoringAuditReader
{
    public const string DefaultAuditDirectory = @"E:\观澜指数估值软件\guanlan\runtime\monitoring_audit";
    private const string AuditSchema = "guanlan-first5-monitoring-audit-v1";
    private const int MaximumAuditBytes = 16 * 1024;
    private static readonly TimeZoneInfo ChinaStandardTime = TimeZoneInfo.FindSystemTimeZoneById("China Standard Time");
    private static readonly Regex FileNamePattern = new("^first5-monitoring-audit-([0-9]{8})-([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\\.json$", RegexOptions.CultureInvariant | RegexOptions.Compiled);
    private static readonly Regex TradeDatePattern = new("^[0-9]{8}$", RegexOptions.CultureInvariant | RegexOptions.Compiled);
    private static readonly Regex ErrorCodePattern = new("^[a-z0-9_]{1,96}$", RegexOptions.CultureInvariant | RegexOptions.Compiled);
    private static readonly Regex Sha256Pattern = new("^[0-9a-f]{64}$", RegexOptions.CultureInvariant | RegexOptions.Compiled);

    public LocalMonitoringAuditResult ReadConfiguredAudit() => Read(DefaultAuditDirectory);

    public LocalMonitoringAuditResult Read(string directory)
    {
        try
        {
            if (string.IsNullOrWhiteSpace(directory) || !IsExistingDirectoryWithoutReparsePoints(directory))
            {
                return LocalMonitoringAuditResult.Unavailable();
            }

            var candidates = Directory.EnumerateFiles(directory, "first5-monitoring-audit-*.json", SearchOption.TopDirectoryOnly)
                // Keep all name-matching candidates at this stage. A malformed or reparse-point
                // record must become Restricted below, not disappear as if no audit existed.
                .Where(path => FileNamePattern.IsMatch(Path.GetFileName(path)))
                .ToArray();
            if (candidates.Length == 0)
            {
                return LocalMonitoringAuditResult.Unavailable();
            }

            var parsed = candidates
                .Select(path => new ParsedAudit(
                    FileNamePattern.Match(Path.GetFileName(path)).Groups[1].Value,
                    TryReadRecord(path)))
                .ToArray();
            var latestVerified = parsed
                .Where(item => item.Result is not null)
                .OrderByDescending(item => item.TradeDate, StringComparer.Ordinal)
                .Select(item => item.Result)
                .FirstOrDefault();
            if (latestVerified is null)
            {
                return LocalMonitoringAuditResult.Restricted();
            }

            // A malformed record on the latest audit date (or a later date) must
            // fail closed. Older malformed history is retained as untrusted
            // archival material and must not erase a newer valid audit result.
            return parsed.Any(item => item.Result is null
                                      && string.CompareOrdinal(item.TradeDate, latestVerified.TradeDate) >= 0)
                ? LocalMonitoringAuditResult.Restricted()
                : latestVerified;
        }
        catch (Exception exception) when (exception is IOException or UnauthorizedAccessException or JsonException or ArgumentException)
        {
            return LocalMonitoringAuditResult.Restricted();
        }
    }

    private static bool IsExpectedRegularAuditFile(string path)
    {
        var fileName = Path.GetFileName(path);
        return FileNamePattern.IsMatch(fileName)
            && File.Exists(path)
            && !HasReparsePointInPath(Path.GetFullPath(path), includeLeaf: true);
    }

    private static LocalMonitoringAuditResult? TryReadRecord(string path)
    {
        var fileNameMatch = FileNamePattern.Match(Path.GetFileName(path));
        if (!fileNameMatch.Success || !TryParseCurrentOrPastTradeDate(fileNameMatch.Groups[1].Value, out _))
        {
            return null;
        }

        var bytes = ReadRegularFileBytes(path, MaximumAuditBytes);
        if (bytes is null)
        {
            return null;
        }

        using var document = ParseUtf8Json(bytes);
        var root = document.RootElement;
        if (!HasExactKeys(root, "schema", "batch_id", "trade_date", "status", "error_code", "exit_code", "completed_at", "monitoring_only", "formal_valuation", "route_count", "receipt_count", "evidence_digest")
            || !HasExactString(root, "schema", AuditSchema)
            || !TryGetString(root, "batch_id", out var batchId)
            || !string.Equals(fileNameMatch.Groups[2].Value, batchId, StringComparison.Ordinal)
            || !TryGetString(root, "trade_date", out var tradeDate)
            || !TryParseCurrentOrPastTradeDate(tradeDate, out _)
            || !string.Equals(fileNameMatch.Groups[1].Value, tradeDate, StringComparison.Ordinal)
            || !TryGetString(root, "status", out var status)
            || !root.TryGetProperty("exit_code", out var exitCodeElement)
            || !exitCodeElement.TryGetInt32(out var exitCode)
            || !TryGetString(root, "completed_at", out var completedAtText)
            || !DateTimeOffset.TryParse(completedAtText, CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out var completedAt)
            || completedAt > DateTimeOffset.UtcNow.AddMinutes(5)
            || !root.TryGetProperty("monitoring_only", out var monitoringOnlyElement)
            || monitoringOnlyElement.ValueKind != JsonValueKind.True
            || !HasExactString(root, "formal_valuation", "disabled")
            || !root.TryGetProperty("route_count", out var routeCountElement)
            || !routeCountElement.TryGetInt32(out var routeCount)
            || routeCount != 5
            || !root.TryGetProperty("receipt_count", out var receiptCountElement)
            || !receiptCountElement.TryGetInt32(out var receiptCount)
            || receiptCount is < 0 or > 5
            || !TryGetString(root, "evidence_digest", out var evidenceDigest)
            || !Sha256Pattern.IsMatch(evidenceDigest))
        {
            return null;
        }

        if (!TryGetString(root, "error_code", out var errorCode)
            || (errorCode.Length != 0 && !ErrorCodePattern.IsMatch(errorCode)))
        {
            return null;
        }

        return status switch
        {
            "pass" when exitCode == 0 && errorCode.Length == 0 && receiptCount == 5 => LocalMonitoringAuditResult.Passed(tradeDate, routeCount, receiptCount),
            "fail" when exitCode != 0 && errorCode.Length != 0 => LocalMonitoringAuditResult.Failed(tradeDate, routeCount, receiptCount, errorCode),
            _ => null,
        };
    }

    private static bool TryParseCurrentOrPastTradeDate(string value, out DateOnly parsed)
    {
        parsed = default;
        if (!TradeDatePattern.IsMatch(value)
            || !DateOnly.TryParseExact(value, "yyyyMMdd", CultureInfo.InvariantCulture, DateTimeStyles.None, out parsed))
        {
            return false;
        }

        var chinaToday = DateOnly.FromDateTime(TimeZoneInfo.ConvertTime(DateTimeOffset.UtcNow, ChinaStandardTime).Date);
        return parsed <= chinaToday;
    }

    private static byte[]? ReadRegularFileBytes(string path, int maximumBytes)
    {
        if (!IsExpectedRegularAuditFile(path))
        {
            return null;
        }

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

    private static bool IsExistingDirectoryWithoutReparsePoints(string path) =>
        Directory.Exists(path) && !HasReparsePointInPath(Path.GetFullPath(path), includeLeaf: true);

    private static bool HasReparsePointInPath(string fullPath, bool includeLeaf)
    {
        var current = includeLeaf ? fullPath : Path.GetDirectoryName(fullPath) ?? throw new ArgumentException("Path has no parent.");
        while (true)
        {
            if ((File.GetAttributes(current) & FileAttributes.ReparsePoint) != 0)
            {
                return true;
            }

            var parent = Directory.GetParent(current);
            if (parent is null)
            {
                return false;
            }

            current = parent.FullName;
        }
    }

    private sealed record ParsedAudit(string TradeDate, LocalMonitoringAuditResult? Result);

    private static JsonDocument ParseUtf8Json(ReadOnlyMemory<byte> bytes) =>
        JsonDocument.Parse(bytes.Length >= 3 && bytes.Span[0] == 0xEF && bytes.Span[1] == 0xBB && bytes.Span[2] == 0xBF ? bytes[3..] : bytes);

    private static bool HasExactKeys(JsonElement item, params string[] expected) =>
        item.ValueKind == JsonValueKind.Object
        && item.EnumerateObject().Select(property => property.Name).Order(StringComparer.Ordinal)
            .SequenceEqual(expected.Order(StringComparer.Ordinal), StringComparer.Ordinal);

    private static bool HasExactString(JsonElement item, string name, string expected) =>
        TryGetString(item, name, out var actual) && string.Equals(actual, expected, StringComparison.Ordinal);

    private static bool TryGetString(JsonElement item, string name, out string value)
    {
        value = string.Empty;
        return item.TryGetProperty(name, out var property)
            && property.ValueKind == JsonValueKind.String
            && (value = property.GetString() ?? string.Empty) is not null;
    }
}
