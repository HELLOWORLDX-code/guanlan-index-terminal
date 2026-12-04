using System.Globalization;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using GuanlanDesktop.Models;

namespace GuanlanDesktop.Services;

/// <summary>
/// Verifies a DPAPI-authenticated, local monitoring-status envelope written by
/// the worker. The desktop never opens SQLite, a credential vault, a provider
/// response, or the network. Any malformed, stale or unsigned input is denied.
/// </summary>
public sealed class LocalMonitoringStatusSnapshotReader
{
    public const string DefaultSnapshotDirectory = @"E:\观澜指数估值软件\guanlan\runtime\desktop_monitoring_status";
    private const string KeyFileName = "monitoring-status-key.dpapi.json";
    private const string EnvelopeFileName = "monitoring-status.envelope.json";
    private const string KeySchema = "guanlan.desktop-monitoring-status-key.v1";
    private const string EnvelopeSchema = "guanlan.desktop-monitoring-status-envelope.v1";
    private const string LegacyPayloadSchema = "guanlan.desktop-monitoring-status.v1";
    private const string PreviousPayloadSchema = "guanlan.desktop-monitoring-status.v2";
    private const string PayloadSchema = "guanlan.desktop-monitoring-status.v3";
    private const int MaximumVaultBytes = 16 * 1024;
    private const int MaximumEnvelopeBytes = 128 * 1024;
    private static readonly TimeZoneInfo ChinaStandardTime = TimeZoneInfo.FindSystemTimeZoneById("China Standard Time");
    private static readonly Regex CanonicalIdPattern = new("^[A-Z0-9]{6,24}$", RegexOptions.CultureInvariant | RegexOptions.Compiled);
    private static readonly Regex TradeDatePattern = new("^$|^[0-9]{8}$", RegexOptions.CultureInvariant | RegexOptions.Compiled);
    // The legacy first-five set remains the strict default for standalone readers and
    // regression tests. The desktop supplies its independently verified catalogue set
    // when monitoring expands beyond the initial cohort.
    private static readonly IReadOnlySet<string> DefaultExpectedIds = new HashSet<string>(StringComparer.Ordinal)
    {
        "000300", "000905", "000922", "H30269", "399971",
    };
    private static readonly IReadOnlyDictionary<string, string> MonitoringText = new Dictionary<string, string>(StringComparer.Ordinal)
    {
        ["waiting"] = "等待校验",
        ["delayed"] = "更新延迟",
        ["restricted"] = "受限",
        ["exception"] = "数据异常",
        ["updated"] = "已更新（监测）",
    };
    private static readonly IReadOnlyDictionary<string, string> ReasonText = new Dictionary<string, string>(StringComparer.Ordinal)
    {
        ["monitoring_not_enabled"] = "监测任务尚未产生本机状态",
        ["market_closed_or_unverified"] = "非交易日或交易日历未确认",
        ["license_unverified"] = "本机来源许可未核验",
        ["first5_e2e_audit_unavailable"] = "本机监测审计暂不可访问；日更保持暂停",
        ["trade_calendar_unverified"] = "交易日历未核验",
        ["network_or_parse_error"] = "来源响应未通过校验",
        ["response_rows_unverified"] = "当日行情字段不完整或未通过校验",
        ["provider_error"] = "来源返回受限结果",
        ["provider_empty_response"] = "来源暂未返回当日数据；系统将按计划重试",
        ["target_point_missing_or_invalid"] = "目标日点位未通过校验",
        ["numeric_value_invalid"] = "监测数值未通过校验",
        ["identity_mismatch"] = "指数身份不匹配",
        ["future_trade_date"] = "日期校验未通过",
        ["duplicate_target_date"] = "目标日记录冲突",
        ["duplicate_trade_date"] = "目标日记录已存在",
        ["index_transaction_failed"] = "本机写入事务未完成",
        ["batch_aborted"] = "本机监测批次已中止",
        ["lease_renewal_failed"] = "本机监测锁续约失败",
        ["update_lock_held"] = "已有本机监测任务正在运行",
        ["route_not_authorized"] = "该指数不在已授权监测路线内",
        ["first5_route_manifest_unavailable"] = "本机监测路线不可用",
        ["first5_route_manifest_invalid"] = "本机监测路线未通过校验",
        ["hard_rejected_930903_variant"] = "该身份已被明确禁止映射",
        ["source_exception"] = "来源处理异常",
        ["license_preflight_required"] = "来源许可预检未完成",
        ["local_status_unavailable"] = "本机监测状态不可用",
        ["updated_monitoring_only"] = "已完成本机监测写入；正式估值仍关闭",
    };
    private static readonly IReadOnlyDictionary<string, int> RolloutStageCounts = new Dictionary<string, int>(StringComparer.Ordinal)
    {
        [""] = 0,
        ["mvp20"] = 20,
        ["next60"] = 60,
        ["next150"] = 150,
        ["remaining69"] = 69,
    };
    private static readonly IReadOnlySet<string> RolloutStates = new HashSet<string>(StringComparer.Ordinal)
    {
        "ready", "blocked", "restricted", "complete",
    };

    public LocalMonitoringStatusSnapshotResult ReadConfiguredSnapshot(IReadOnlySet<string>? allowedCanonicalIds = null) =>
        Read(DefaultSnapshotDirectory, allowedCanonicalIds);

    /// <summary>
    /// Reads a signed status envelope. With no supplied identity set, this remains
    /// exactly the first-five contract. With a hash-verified catalogue set, an
    /// envelope may contain a non-empty unique subset of that catalogue only.
    /// </summary>
    public LocalMonitoringStatusSnapshotResult Read(string directory, IReadOnlySet<string>? allowedCanonicalIds = null)
    {
        try
        {
            var expectedIds = allowedCanonicalIds is null
                ? DefaultExpectedIds
                : NormalizeAllowedCanonicalIds(allowedCanonicalIds);
            var requireExactSet = allowedCanonicalIds is null;
            if (expectedIds.Count == 0)
            {
                return LocalMonitoringStatusSnapshotResult.Restricted();
            }

            if (string.IsNullOrWhiteSpace(directory) || !IsExistingDirectoryWithoutReparsePoints(directory))
            {
                return LocalMonitoringStatusSnapshotResult.Unavailable();
            }

            var root = Path.GetFullPath(directory);
            var keyBytes = ReadRegularFileBytes(ResolveChild(root, KeyFileName), MaximumVaultBytes);
            var envelopeBytes = ReadRegularFileBytes(ResolveChild(root, EnvelopeFileName), MaximumEnvelopeBytes);
            if (keyBytes is null || envelopeBytes is null || !TryReadKey(keyBytes, out var key))
            {
                return LocalMonitoringStatusSnapshotResult.Restricted();
            }

            return TryReadEnvelope(envelopeBytes, key, expectedIds, requireExactSet, out var result)
                ? result
                : LocalMonitoringStatusSnapshotResult.Restricted();
        }
        catch (Exception exception) when (exception is IOException or UnauthorizedAccessException or JsonException or ArgumentException or CryptographicException or FormatException)
        {
            return LocalMonitoringStatusSnapshotResult.Restricted();
        }
    }

    private static bool TryReadKey(ReadOnlyMemory<byte> bytes, out byte[] key)
    {
        key = [];
        using var document = ParseUtf8Json(bytes);
        var root = document.RootElement;
        if (!HasExactKeys(root, "schema", "protectedKeyBase64") || !HasExactString(root, "schema", KeySchema) || !TryGetString(root, "protectedKeyBase64", out var encoded))
        {
            return false;
        }

        try
        {
            var protectedBytes = Convert.FromBase64String(encoded);
            key = CurrentUserDpapi.Unprotect(protectedBytes);
            return key.Length == 32;
        }
        catch (FormatException)
        {
            return false;
        }
    }

    private static IReadOnlySet<string> NormalizeAllowedCanonicalIds(IReadOnlySet<string> allowedCanonicalIds)
    {
        if (allowedCanonicalIds.Count is 0 or > 299)
        {
            return new HashSet<string>(StringComparer.Ordinal);
        }

        var normalized = new HashSet<string>(StringComparer.Ordinal);
        foreach (var candidate in allowedCanonicalIds)
        {
            if (string.IsNullOrWhiteSpace(candidate)
                || !CanonicalIdPattern.IsMatch(candidate)
                || candidate.Contains("930903", StringComparison.Ordinal)
                || !normalized.Add(candidate))
            {
                return new HashSet<string>(StringComparer.Ordinal);
            }
        }

        return normalized;
    }

    private static bool TryReadEnvelope(
        ReadOnlyMemory<byte> bytes,
        byte[] key,
        IReadOnlySet<string> allowedIds,
        bool requireExactSet,
        out LocalMonitoringStatusSnapshotResult result)
    {
        result = LocalMonitoringStatusSnapshotResult.Restricted();
        using var document = ParseUtf8Json(bytes);
        var root = document.RootElement;
        if (!HasExactKeys(root, "schema", "payloadBase64", "payloadSha256", "hmacSha256")
            || !HasExactString(root, "schema", EnvelopeSchema)
            || !TryGetString(root, "payloadBase64", out var encodedPayload)
            || !TryGetString(root, "payloadSha256", out var expectedDigest)
            || !TryGetString(root, "hmacSha256", out var expectedHmac)
            || !IsHexDigest(expectedDigest)
            || !IsHexDigest(expectedHmac))
        {
            return false;
        }

        byte[] payload;
        try { payload = Convert.FromBase64String(encodedPayload); }
        catch (FormatException) { return false; }
        if (payload.Length is 0 or > MaximumEnvelopeBytes || !FixedTimeHexMatches(SHA256.HashData(payload), expectedDigest) || !FixedTimeHexMatches(HMACSHA256.HashData(key, payload), expectedHmac))
        {
            return false;
        }

        using var payloadDocument = ParseUtf8Json(payload);
        var body = payloadDocument.RootElement;
        var isLegacyPayload = HasExactKeys(body, "schema", "generatedAt", "expiresAt", "entries")
                              && HasExactString(body, "schema", LegacyPayloadSchema);
        var isV2Payload = HasExactKeys(body, "schema", "generatedAt", "expiresAt", "entries", "rollout")
                          && HasExactString(body, "schema", PreviousPayloadSchema);
        var isV3Payload = HasExactKeys(body, "schema", "generatedAt", "expiresAt", "entries", "rollout")
                          && HasExactString(body, "schema", PayloadSchema);
        var hasRollout = isV2Payload || isV3Payload;
        var hasProgressMetadata = isV3Payload;
        var rollout = LocalMonitoringRolloutStatus.Unavailable();
        if ((!isLegacyPayload && !isV2Payload && !isV3Payload)
            || !TryGetString(body, "generatedAt", out var generatedAtText)
            || !TryGetString(body, "expiresAt", out var expiresAtText)
            || !body.TryGetProperty("entries", out var entriesElement)
            || entriesElement.ValueKind != JsonValueKind.Array
            || entriesElement.GetArrayLength() is 0 or > 299
            || (requireExactSet && entriesElement.GetArrayLength() != allowedIds.Count)
            || (!requireExactSet && entriesElement.GetArrayLength() > allowedIds.Count)
            || !DateTimeOffset.TryParse(generatedAtText, CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out var generatedAt)
            || !DateTimeOffset.TryParse(expiresAtText, CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out var expiresAt)
            || generatedAt > expiresAt
            || generatedAt > DateTimeOffset.UtcNow.AddMinutes(5)
            || expiresAt <= DateTimeOffset.UtcNow
            || expiresAt - generatedAt > TimeSpan.FromHours(49))
        {
            return false;
        }
        if (hasRollout
            && (!body.TryGetProperty("rollout", out var rolloutElement)
                || !TryReadRollout(rolloutElement, out rollout)))
        {
            return false;
        }
        var mapped = new Dictionary<string, LocalMonitoringStatus>(StringComparer.Ordinal);
        foreach (var item in entriesElement.EnumerateArray())
        {
            if (!TryReadEntry(item, allowedIds, hasProgressMetadata, out var id, out var status) || !mapped.TryAdd(id, status))
            {
                return false;
            }
        }
        if (requireExactSet && !mapped.Keys.ToHashSet(StringComparer.Ordinal).SetEquals(allowedIds))
        {
            return false;
        }
        var localGeneratedAt = TimeZoneInfo.ConvertTime(generatedAt, ChinaStandardTime);
        result = LocalMonitoringStatusSnapshotResult.Verified(
            mapped,
            $"状态更新时间：{localGeneratedAt:yyyy-MM-dd HH:mm}（中国标准时间）",
            rollout);
        return true;
    }

    private static bool TryReadRollout(JsonElement element, out LocalMonitoringRolloutStatus rollout)
    {
        rollout = LocalMonitoringRolloutStatus.Unavailable();
        if (!HasExactKeys(element, "activeRouteCount", "completedCohortCount", "nextStage", "nextStageRouteCount", "nextStageState", "formalState")
            || !element.TryGetProperty("activeRouteCount", out var activeElement)
            || !activeElement.TryGetInt32(out var activeCount)
            || !element.TryGetProperty("completedCohortCount", out var completedElement)
            || !completedElement.TryGetInt32(out var completedCount)
            || !TryGetString(element, "nextStage", out var nextStage)
            || !element.TryGetProperty("nextStageRouteCount", out var stageCountElement)
            || !stageCountElement.TryGetInt32(out var stageCount)
            || !TryGetString(element, "nextStageState", out var stageState)
            || !HasExactString(element, "formalState", "disabled")
            || activeCount is < 0 or > 299
            || completedCount is < 0 or > 5
            || !RolloutStageCounts.TryGetValue(nextStage, out var expectedStageCount)
            || stageCount != expectedStageCount
            || !RolloutStates.Contains(stageState)
            || (stageState == "complete" && nextStage.Length != 0))
        {
            return false;
        }

        var stageText = nextStage switch
        {
            "mvp20" => "MVP20（20 条）",
            "next60" => "第二批（60 条）",
            "next150" => "第三批（150 条）",
            "remaining69" => "最后一批（69 条）",
            _ => "全部受控批次",
        };
        var stateText = stageState switch
        {
            "ready" => $"下一阶段：{stageText} 已准入，等待受控启动。",
            "blocked" => $"下一阶段：{stageText} 尚待上一批审计通过。",
            "complete" => "所有受控监测批次已完成审计。",
            _ => $"下一阶段：{stageText} 的本机准入状态受限。",
        };
        rollout = new LocalMonitoringRolloutStatus(
            $"当前日更范围：{activeCount:N0} 条；已完成审计阶段：{completedCount:N0}。",
            $"{stateText} 正式估值始终关闭。"
        );
        return true;
    }

    private static bool TryReadEntry(
        JsonElement item,
        IReadOnlySet<string> allowedIds,
        bool hasProgressMetadata,
        out string id,
        out LocalMonitoringStatus status)
    {
        id = string.Empty;
        status = default!;
        var expectedKeys = hasProgressMetadata
            ? new[] { "canonicalId", "monitoringState", "reasonCode", "targetTradeDate", "lastValidTradeDate", "retryCount" }
            : new[] { "canonicalId", "monitoringState", "reasonCode", "targetTradeDate" };
        if (!HasExactKeys(item, expectedKeys)
            || !TryGetString(item, "canonicalId", out id)
            || !TryGetString(item, "monitoringState", out var monitoringState)
            || !TryGetString(item, "reasonCode", out var reasonCode)
            || !TryGetString(item, "targetTradeDate", out var targetTradeDate)
            || !CanonicalIdPattern.IsMatch(id)
            || !allowedIds.Contains(id)
            || !MonitoringText.TryGetValue(monitoringState, out var monitoringText)
            || !ReasonText.TryGetValue(reasonCode, out var reasonText)
            || !TradeDatePattern.IsMatch(targetTradeDate)
            || !IsCurrentOrPastChinaTradeDate(targetTradeDate))
        {
            return false;
        }

        var lastValidTradeDate = string.Empty;
        var retryCount = 0;
        if (hasProgressMetadata)
        {
            if (!TryGetString(item, "lastValidTradeDate", out lastValidTradeDate)
                || !item.TryGetProperty("retryCount", out var retryElement)
                || !retryElement.TryGetInt32(out retryCount)
                || !TradeDatePattern.IsMatch(lastValidTradeDate)
                || !IsCurrentOrPastChinaTradeDate(lastValidTradeDate)
                || (targetTradeDate.Length > 0 && lastValidTradeDate.Length > 0 && string.CompareOrdinal(lastValidTradeDate, targetTradeDate) > 0)
                || retryCount is < 0 or > 99)
            {
                return false;
            }
        }

        status = new LocalMonitoringStatus(monitoringText, reasonText, targetTradeDate, lastValidTradeDate, retryCount);
        return true;
    }

    private static bool IsCurrentOrPastChinaTradeDate(string targetTradeDate)
    {
        if (targetTradeDate.Length == 0)
        {
            return true;
        }

        if (!DateOnly.TryParseExact(targetTradeDate, "yyyyMMdd", CultureInfo.InvariantCulture, DateTimeStyles.None, out var parsed))
        {
            return false;
        }

        var chinaToday = DateOnly.FromDateTime(TimeZoneInfo.ConvertTime(DateTimeOffset.UtcNow, ChinaStandardTime).Date);
        return parsed <= chinaToday;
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

    private static bool IsExistingDirectoryWithoutReparsePoints(string path) => Directory.Exists(path) && !HasReparsePointInPath(Path.GetFullPath(path), true);
    private static bool IsExistingFileWithoutReparsePoints(string path) => File.Exists(path) && !HasReparsePointInPath(Path.GetFullPath(path), true);
    private static bool HasReparsePointInPath(string fullPath, bool includeLeaf)
    {
        var current = includeLeaf ? fullPath : Path.GetDirectoryName(fullPath) ?? throw new ArgumentException("Path has no parent.");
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
    private static bool IsHexDigest(string value) => value.Length == 64 && value.All(character => character is >= '0' and <= '9' or >= 'a' and <= 'f' or >= 'A' and <= 'F');
    private static bool FixedTimeHexMatches(byte[] actual, string expected) => CryptographicOperations.FixedTimeEquals(Encoding.ASCII.GetBytes(Convert.ToHexString(actual)), Encoding.ASCII.GetBytes(expected.ToUpperInvariant()));
}
