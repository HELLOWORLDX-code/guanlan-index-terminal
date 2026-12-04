using System.Globalization;
using System.Text.Json;
using System.Text.RegularExpressions;
using GuanlanDesktop.Models;

namespace GuanlanDesktop.Services;

/// <summary>
/// Reads only the bounded start marker produced by the natural first-five scheduled audit.
/// It never opens SQLite, receipts, credentials, provider responses, task configuration, or the network.
/// A detected marker is informational only and is deliberately not used by rollout or valuation gates.
/// </summary>
public sealed class LocalMonitoringAuditCheckpointReader
{
    public const string DefaultAuditDirectory = @"E:\观澜指数估值软件\guanlan\runtime\monitoring_audit";
    private const string Schema = "guanlan.first5-task-checkpoint-v1";
    private const int MaximumBytes = 4 * 1024;
    private static readonly TimeZoneInfo ChinaStandardTime = TimeZoneInfo.FindSystemTimeZoneById("China Standard Time");
    private static readonly Regex FileNamePattern = new("^first5-task-checkpoint-([0-9]{8})-([0-9a-f]{32})\\.json$", RegexOptions.CultureInvariant | RegexOptions.Compiled);
    private static readonly Regex TradeDatePattern = new("^[0-9]{8}$", RegexOptions.CultureInvariant | RegexOptions.Compiled);

    public LocalMonitoringAuditCheckpointResult ReadConfiguredCheckpoint() => Read(DefaultAuditDirectory);

    public LocalMonitoringAuditCheckpointResult Read(string directory)
    {
        try
        {
            if (string.IsNullOrWhiteSpace(directory) || !IsExistingDirectoryWithoutReparsePoints(directory))
            {
                return LocalMonitoringAuditCheckpointResult.Unavailable();
            }

            var candidates = Directory.EnumerateFiles(directory, "first5-task-checkpoint-*.json", SearchOption.TopDirectoryOnly)
                .Where(path => FileNamePattern.IsMatch(Path.GetFileName(path)))
                .ToArray();
            if (candidates.Length == 0)
            {
                return LocalMonitoringAuditCheckpointResult.Unavailable();
            }

            var parsed = candidates
                .Select(path => new ParsedCheckpoint(FileNamePattern.Match(Path.GetFileName(path)).Groups[1].Value, TryReadRecord(path)))
                .ToArray();
            var latest = parsed
                .Where(item => item.Result is not null)
                .OrderByDescending(item => item.TradeDate, StringComparer.Ordinal)
                .Select(item => item.Result)
                .FirstOrDefault();
            if (latest is null)
            {
                return LocalMonitoringAuditCheckpointResult.Restricted();
            }

            return parsed.Any(item => item.Result is null && string.CompareOrdinal(item.TradeDate, latest.TradeDate) >= 0)
                ? LocalMonitoringAuditCheckpointResult.Restricted()
                : latest;
        }
        catch (Exception exception) when (exception is IOException or UnauthorizedAccessException or JsonException or ArgumentException)
        {
            return LocalMonitoringAuditCheckpointResult.Restricted();
        }
    }

    private static LocalMonitoringAuditCheckpointResult? TryReadRecord(string path)
    {
        var match = FileNamePattern.Match(Path.GetFileName(path));
        if (!match.Success || !TryParseCurrentOrPastTradeDate(match.Groups[1].Value, out _))
        {
            return null;
        }

        var bytes = ReadRegularFileBytes(path);
        if (bytes is null)
        {
            return null;
        }

        using var document = ParseUtf8Json(bytes);
        var root = document.RootElement;
        if (!HasExactKeys(root, "schema", "trade_date", "stage", "recorded_at", "monitoring_only", "formal_valuation")
            || !HasExactString(root, "schema", Schema)
            || !TryGetString(root, "trade_date", out var tradeDate)
            || !string.Equals(tradeDate, match.Groups[1].Value, StringComparison.Ordinal)
            || !TryParseCurrentOrPastTradeDate(tradeDate, out _)
            || !HasExactString(root, "stage", "started")
            || !TryGetString(root, "recorded_at", out var recordedAtText)
            || !DateTimeOffset.TryParse(recordedAtText, CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out var recordedAt)
            || recordedAt > DateTimeOffset.UtcNow.AddMinutes(5)
            || !root.TryGetProperty("monitoring_only", out var monitoringOnly)
            || monitoringOnly.ValueKind != JsonValueKind.True
            || !HasExactString(root, "formal_valuation", "disabled"))
        {
            return null;
        }

        return LocalMonitoringAuditCheckpointResult.Detected(tradeDate);
    }

    private static byte[]? ReadRegularFileBytes(string path)
    {
        if (!FileNamePattern.IsMatch(Path.GetFileName(path)) || !File.Exists(path) || HasReparsePointInPath(Path.GetFullPath(path), includeLeaf: true))
        {
            return null;
        }

        using var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read, 4096, FileOptions.SequentialScan);
        if (stream.Length <= 0 || stream.Length > MaximumBytes)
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

    private static bool TryParseCurrentOrPastTradeDate(string value, out DateOnly parsed)
    {
        parsed = default;
        if (!TradeDatePattern.IsMatch(value) || !DateOnly.TryParseExact(value, "yyyyMMdd", CultureInfo.InvariantCulture, DateTimeStyles.None, out parsed))
        {
            return false;
        }

        var chinaToday = DateOnly.FromDateTime(TimeZoneInfo.ConvertTime(DateTimeOffset.UtcNow, ChinaStandardTime).Date);
        return parsed <= chinaToday;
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

    private static JsonDocument ParseUtf8Json(ReadOnlyMemory<byte> bytes) =>
        JsonDocument.Parse(bytes.Length >= 3 && bytes.Span[0] == 0xEF && bytes.Span[1] == 0xBB && bytes.Span[2] == 0xBF ? bytes[3..] : bytes);

    private static bool HasExactKeys(JsonElement item, params string[] expected) =>
        item.ValueKind == JsonValueKind.Object && item.EnumerateObject().Select(property => property.Name).Order(StringComparer.Ordinal)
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

    private sealed record ParsedCheckpoint(string TradeDate, LocalMonitoringAuditCheckpointResult? Result);
}