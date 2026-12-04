using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using GuanlanDesktop.Models;
using GuanlanDesktop.Services;

if (args.Length == 1 && string.Equals(args[0], "--configured-status-probe", StringComparison.Ordinal))
{
    const string statusDirectory = @"E:\观澜指数估值软件\guanlan\runtime\desktop_monitoring_status";
    const string catalogPath = @"E:\观澜指数估值软件\商业版终端\desktop\GuanlanDesktop\Configuration\catalog_snapshot\catalog.snapshot.json";
    using var catalogDocument = JsonDocument.Parse(File.ReadAllBytes(catalogPath));
    var allowedIds = catalogDocument.RootElement.GetProperty("catalog")
        .EnumerateArray()
        .Select(item => item.GetProperty("canonicalId").GetString() ?? string.Empty)
        .Where(id => !string.IsNullOrWhiteSpace(id) && !id.Contains("930903", StringComparison.Ordinal))
        .ToHashSet(StringComparer.Ordinal);
    var configured = new LocalMonitoringStatusSnapshotReader().Read(statusDirectory, allowedIds);
    Console.WriteLine($"CONFIGURED_STATUS_STATE={configured.State}");
    Console.WriteLine($"CONFIGURED_STATUS_ENTRY_COUNT={configured.Entries.Count}");
    Console.WriteLine($"CONFIGURED_ALLOWED_ID_COUNT={allowedIds.Count}");
    if (!configured.IsVerified || configured.Entries.Count != allowedIds.Count)
    {
        throw new InvalidOperationException("Configured local monitoring status is not accepted by the desktop reader.");
    }

    return;
}

var root = Path.Combine(Path.GetTempPath(), $"guanlan-monitoring-status-{Guid.NewGuid():N}");
Directory.CreateDirectory(root);

try
{
    var key = RandomNumberGenerator.GetBytes(32);
    WriteVault(root, key);
    WriteEnvelope(root, key, DateTimeOffset.UtcNow.AddHours(1));
    var reader = new LocalMonitoringStatusSnapshotReader();
    var verified = reader.Read(root);
    Assert(verified.State == LocalMonitoringStatusSnapshotState.Verified, "valid DPAPI-authenticated monitoring state is accepted");
    Assert(verified.Entries.Count == 5, "only the five authorized monitoring identities are projected");
    Assert(verified.Entries["000300"].MonitoringText == "受限", "closed-market state remains restricted");
    Assert(verified.Entries["000300"].ReasonText == "当日行情字段不完整或未通过校验", "response-row validation failure has a fixed Chinese explanation");
    Assert(verified.Entries["000905"].MonitoringText == "已更新（监测）", "closed accepted batch may display monitoring-only updated state");
    Assert(verified.Entries["000300"].LastValidTradeDate == "20260814" && verified.Entries["000300"].RetryCount == 2,
        "signed v3 status exposes last-valid date and retry count without a market value");
    Assert(verified.SafeRollout.StatusText.Contains("当前日更范围：5 条", StringComparison.Ordinal), "signed rollout status exposes only the controlled active-range count");
    Assert(verified.SafeRollout.DetailText.Contains("MVP20（20 条） 已准入", StringComparison.Ordinal), "signed rollout status makes the next controlled cohort explicit");
    Assert(!JsonSerializer.Serialize(verified).Contains("close", StringComparison.OrdinalIgnoreCase), "reader result has no market value field");
    Assert(!JsonSerializer.Serialize(verified).Contains("valuation", StringComparison.OrdinalIgnoreCase), "reader result has no valuation field");

    WriteEnvelope(root, key, DateTimeOffset.UtcNow.AddHours(1), providerEmptyResponse: true);
    var delayed = reader.Read(root);
    var emptyResponseEntry = delayed.Entries["000300"];
    Assert(delayed.State == LocalMonitoringStatusSnapshotState.Verified
        && emptyResponseEntry.MonitoringText == "更新延迟"
        && emptyResponseEntry.ReasonText == "来源暂未返回当日数据；系统将按计划重试"
        && emptyResponseEntry.LastValidTradeDate == "20260814"
        && emptyResponseEntry.RetryCount == 4,
        "empty provider response stays delayed with a fixed Chinese retry explanation");

    WriteEnvelope(root, key, DateTimeOffset.UtcNow.AddHours(1), auditUnavailable: true);
    var auditUnavailable = reader.Read(root);
    Assert(auditUnavailable.State == LocalMonitoringStatusSnapshotState.Verified
        && auditUnavailable.Entries["000300"].MonitoringText == "受限"
        && auditUnavailable.Entries["000300"].ReasonText == "本机监测审计暂不可访问；日更保持暂停",
        "inaccessible audit store has a fixed concise Chinese explanation");

    WriteEnvelope(root, key, DateTimeOffset.UtcNow.AddHours(1), includeProgressMetadata: false);
    var compatibleV2 = reader.Read(root);
    Assert(compatibleV2.State == LocalMonitoringStatusSnapshotState.Verified
        && compatibleV2.Entries["000300"].LastValidTradeDate.Length == 0
        && compatibleV2.Entries["000300"].RetryCount == 0,
        "signed v2 status remains compatible with empty progress metadata");
    WriteEnvelope(root, key, DateTimeOffset.UtcNow.AddHours(1));

    var envelopePath = Path.Combine(root, "monitoring-status.envelope.json");
    var tampered = JsonSerializer.Deserialize<Dictionary<string, object?>>(File.ReadAllText(envelopePath, Encoding.UTF8))!;
    tampered["hmacSha256"] = new string('0', 64);
    File.WriteAllText(envelopePath, JsonSerializer.Serialize(tampered), Encoding.UTF8);
    Assert(reader.Read(root).State == LocalMonitoringStatusSnapshotState.Restricted, "payload signature mismatch is rejected");

    WriteEnvelope(root, key, DateTimeOffset.UtcNow.AddMinutes(-1));
    Assert(reader.Read(root).State == LocalMonitoringStatusSnapshotState.Restricted, "expired status snapshot is rejected");
    Console.WriteLine("PASS: Local monitoring-status snapshot reader fail-closed self-test.");
}
finally
{
    Directory.Delete(root, recursive: true);
}

static void WriteVault(string root, byte[] key)
{
    var protectedKey = CurrentUserDpapi.Protect(key);
    var vault = new Dictionary<string, object?> { ["schema"] = "guanlan.desktop-monitoring-status-key.v1", ["protectedKeyBase64"] = Convert.ToBase64String(protectedKey) };
    File.WriteAllText(Path.Combine(root, "monitoring-status-key.dpapi.json"), JsonSerializer.Serialize(vault), Encoding.UTF8);
}

static void WriteEnvelope(string root, byte[] key, DateTimeOffset expiresAt, bool includeProgressMetadata = true,
    bool providerEmptyResponse = false, bool auditUnavailable = false)
{
    var entries = new[]
    {
        auditUnavailable
            ? Entry("000300", "restricted", "first5_e2e_audit_unavailable", "20260815", "20260814", 0, includeProgressMetadata)
            : providerEmptyResponse
            ? Entry("000300", "delayed", "provider_empty_response", "20260815", "20260814", 4, includeProgressMetadata)
            : Entry("000300", "restricted", "response_rows_unverified", "20260815", "20260814", 2, includeProgressMetadata),
        Entry("000905", "updated", "updated_monitoring_only", "20260814", "20260814", 0, includeProgressMetadata),
        Entry("000922", "waiting", "monitoring_not_enabled", "", "", 0, includeProgressMetadata),
        Entry("H30269", "waiting", "monitoring_not_enabled", "", "", 0, includeProgressMetadata),
        Entry("399971", "waiting", "monitoring_not_enabled", "", "", 0, includeProgressMetadata),
    };
    var rollout = new Dictionary<string, object?>
    {
        ["activeRouteCount"] = 5,
        ["completedCohortCount"] = 1,
        ["nextStage"] = "mvp20",
        ["nextStageRouteCount"] = 20,
        ["nextStageState"] = "ready",
        ["formalState"] = "disabled",
    };
    var payload = new Dictionary<string, object?> { ["schema"] = includeProgressMetadata ? "guanlan.desktop-monitoring-status.v3" : "guanlan.desktop-monitoring-status.v2", ["generatedAt"] = DateTimeOffset.UtcNow.AddMinutes(-1).ToString("O"), ["expiresAt"] = expiresAt.ToString("O"), ["entries"] = entries, ["rollout"] = rollout };
    var payloadBytes = JsonSerializer.SerializeToUtf8Bytes(payload);
    var envelope = new Dictionary<string, object?> { ["schema"] = "guanlan.desktop-monitoring-status-envelope.v1", ["payloadBase64"] = Convert.ToBase64String(payloadBytes), ["payloadSha256"] = Convert.ToHexString(SHA256.HashData(payloadBytes)).ToLowerInvariant(), ["hmacSha256"] = Convert.ToHexString(HMACSHA256.HashData(key, payloadBytes)).ToLowerInvariant() };
    File.WriteAllText(Path.Combine(root, "monitoring-status.envelope.json"), JsonSerializer.Serialize(envelope), Encoding.UTF8);
}

static Dictionary<string, object?> Entry(
    string canonicalId,
    string monitoringState,
    string reasonCode,
    string targetTradeDate,
    string lastValidTradeDate,
    int retryCount,
    bool includeProgressMetadata)
{
    var entry = new Dictionary<string, object?>
    {
        ["canonicalId"] = canonicalId,
        ["monitoringState"] = monitoringState,
        ["reasonCode"] = reasonCode,
        ["targetTradeDate"] = targetTradeDate,
    };
    if (includeProgressMetadata)
    {
        entry["lastValidTradeDate"] = lastValidTradeDate;
        entry["retryCount"] = retryCount;
    }
    return entry;
}

static void Assert(bool condition, string description)
{
    if (!condition) throw new InvalidOperationException(description);
    Console.WriteLine($"PASS: {description}");
}
