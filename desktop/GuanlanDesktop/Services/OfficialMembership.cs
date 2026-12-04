using System.Security.Cryptography;
using System.Text.Json;

namespace GuanlanDesktop.Services;

/// <summary>Database-derived, reviewed membership only; never holdings weights or PIT.</summary>
internal sealed record OfficialMembership(JsonElement Data)
{
    internal const string ProjectionHash = "94EC3F4D5707BB2C73F3F3165D73B24CA397396C0D6F64D2508BB5611BC43C09";
    internal const string SourceHash = "05B09DBC9F59BAF00F1D2E03D4D78EC18DE3E417352BDFAA2F9AB216F321D944";
    internal const string Folder = @"E:\观澜指数估值软件\guanlan\data\official_membership\000300-20260828";
    internal const string RuntimeFile = @"E:\观澜指数估值软件\guanlan\data\official_membership\membership.dpapi.json";
    internal DateTimeOffset? CheckedAt { get; init; }
    internal string CheckStatus { get; init; } = "尚无检查记录";
    internal string AsOf => Data.GetProperty("asOf").GetString()!;
    internal JsonElement[] Members => Data.GetProperty("members").EnumerateArray().ToArray();
    internal static OfficialMembership? Load(string? code)
    {
        if (code != "000300") return null;
        try
        {
            if (File.Exists(RuntimeFile))
            {
                try
                {
                    if (new FileInfo(RuntimeFile).Length > 131072) throw new JsonException("Oversized membership envelope");
                    return ParseProtected(File.ReadAllBytes(RuntimeFile));
                }
                catch (Exception e) when (e is IOException or UnauthorizedAccessException or JsonException or CryptographicException or FormatException or InvalidOperationException or KeyNotFoundException)
                {
                    // A broken refresh must not erase the reviewed baseline.
                    return Parse(File.ReadAllBytes(Path.Combine(Folder, "membership.json")),
                        File.ReadAllBytes(Path.Combine(Folder, "000300cons.xls"))) with { CheckStatus = "刷新未通过核验 · 显示保留名单" };
                }
            }
            var projection = Path.Combine(Folder, "membership.json");
            var source = Path.Combine(Folder, "000300cons.xls");
            if (new FileInfo(projection).Length > 131072 || new FileInfo(source).Length > 2000000) return null;
            return Parse(File.ReadAllBytes(projection), File.ReadAllBytes(source));
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException or JsonException) { return null; }
    }

    internal static OfficialMembership ParseProtected(byte[] bytes)
    {
        if (bytes.Length is 0 or > 131072) throw new JsonException("Invalid envelope size");
        using var envelope = JsonDocument.Parse(bytes);
        var e = envelope.RootElement;
        if (e.EnumerateObject().Count() != 2 || e.GetProperty("schema").GetString() != "guanlan.membership-protected.v1")
            throw new JsonException("Invalid envelope");
        var plain = CurrentUserDpapi.Unprotect(Convert.FromBase64String(e.GetProperty("protectedPayloadBase64").GetString()!));
        return ParsePublished(plain, DateTimeOffset.UtcNow);
    }

    internal static OfficialMembership ParsePublished(byte[] plain, DateTimeOffset now)
    {
        if (plain.Length is 0 or > 65536) throw new JsonException("Invalid payload size");
        using var doc = JsonDocument.Parse(plain);
        var body = doc.RootElement;
        if (body.EnumerateObject().Count() != 4 || body.GetProperty("schema").GetString() != "guanlan.membership-desktop.v1"
            || !DateTimeOffset.TryParse(body.GetProperty("publishedAt").GetString(), out var published) || published > now.AddMinutes(5))
            throw new JsonException("Invalid publication");
        var data = body.GetProperty("membership");
        var chinaToday = DateOnly.FromDateTime(now.ToOffset(TimeSpan.FromHours(8)).DateTime);
        if (data.EnumerateObject().Count() != 7 || data.GetProperty("schema").GetString() != "guanlan.membership-only.v1"
            || data.GetProperty("code").GetString() != "000300.CSI"
            || data.GetProperty("scope").GetString() != "names_codes_exchanges_only"
            || data.GetProperty("source").GetString() != "https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/file/autofile/cons/000300cons.xls"
            || !DateOnly.TryParseExact(data.GetProperty("asOf").GetString(), "yyyy-MM-dd", out var asOf)
            || asOf > chinaToday || asOf < new DateOnly(2005,4,8)
            || !System.Text.RegularExpressions.Regex.IsMatch(data.GetProperty("sourceSha256").GetString() ?? "", "^[A-F0-9]{64}$"))
            throw new JsonException("Invalid membership identity");
        var members = data.GetProperty("members");
        if (members.GetArrayLength() != 300) throw new JsonException("Incomplete membership");
        var codes = new HashSet<string>(StringComparer.Ordinal);
        foreach (var member in members.EnumerateArray())
        {
            var code = member.GetProperty("code").GetString() ?? "";
            var name = member.GetProperty("name").GetString() ?? "";
            if (member.EnumerateObject().Count() != 3 || !System.Text.RegularExpressions.Regex.IsMatch(code, "^[0-9]{6}$")
                || !codes.Add(code) || name.Length is 0 or > 64 || name.Trim() != name || name.Any(char.IsControl)
                || member.GetProperty("exchange").GetString() is not ("上海证券交易所" or "深圳证券交易所"))
                throw new JsonException("Invalid member");
        }
        var result = new OfficialMembership(data.Clone());
        var check = body.GetProperty("check");
        if (check.ValueKind == JsonValueKind.Null) return result;
        if (check.EnumerateObject().Count() != 3 || !DateTimeOffset.TryParse(check.GetProperty("checkedAt").GetString(), out var at)
            || at > published || DateOnly.FromDateTime(at.ToOffset(TimeSpan.FromHours(8)).DateTime) < asOf)
            throw new JsonException("Invalid check time");
        var status = check.GetProperty("status").GetString() switch
        {
            "unchanged" => "名单无变化",
            "updated" => "名单已更新",
            "admission_failed" => "新名单入库失败 · 保留旧版",
            "initial_version_pending_review" or "new_version_pending_review" => "新名单待核验",
            "source_date_regressed" => "来源日期倒退",
            "same_date_conflict" => "同日名单冲突",
            "accepted_snapshot_invalid" => "保留名单待核验",
            "fetch_failed" => "官方检查失败",
            "file_read_failed" => "文件读取失败",
            "source_validation_failed" => "来源校验失败",
            "artifact_store_failed" => "文件保存失败",
            _ => throw new JsonException("Invalid check status")
        };
        var mode = check.GetProperty("mode").GetString();
        if (mode is not ("online" or "local_file")) throw new JsonException("Invalid check mode");
        if (mode == "local_file") status = "本地核验 · " + status;
        if (now - at > TimeSpan.FromDays(2)) status = "检查记录已过期";
        return result with { CheckedAt = at, CheckStatus = status };
    }
    internal static OfficialMembership Parse(byte[] projection, byte[] source)
    {
        if (Convert.ToHexString(SHA256.HashData(projection)) != ProjectionHash
            || Convert.ToHexString(SHA256.HashData(source)) != SourceHash)
            throw new JsonException("Unreviewed membership");
        using var doc = JsonDocument.Parse(projection);
        var root = doc.RootElement;
        if (root.GetProperty("code").GetString() != "000300.CSI"
            || root.GetProperty("asOf").GetString() != "2026-08-28"
            || root.GetProperty("schema").GetString() != "guanlan.membership-only.v1"
            || root.GetProperty("scope").GetString() != "names_codes_exchanges_only"
            || root.GetProperty("members").GetArrayLength() != 300)
            throw new JsonException("Membership scope mismatch");
        return new(root.Clone());
    }
}
