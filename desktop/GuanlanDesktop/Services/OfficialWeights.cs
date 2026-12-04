using System.Security.Cryptography;
using System.Text.Json;

namespace GuanlanDesktop.Services;

/// <summary>Reviewed month-end weights; never merged with a later membership list.</summary>
internal sealed record OfficialWeights(JsonElement Data)
{
    internal const string RuntimeFile = @"E:\观澜指数估值软件\guanlan\data\official_weights\weights.dpapi.json";
    internal const string SourceUrl = "https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/file/autofile/closeweight/000300closeweight.xls";
    internal DateTimeOffset? CheckedAt { get; init; }
    internal string CheckStatus { get; init; } = "保留的已核验快照";
    internal const string RawHash = "7F3B82CB03BDEC62A04E2077C1A4F01E5E1F6F26D6FAAD73E8378836B76EBAC0";
    internal const string ProjectionHash = "52DFDBF82F683429A6CE0C15664E2983DDEDD8A216893392B64066BBCDF5CAF2";
    internal static readonly string DirectoryPath = @"E:\观澜指数估值软件\guanlan\data\source_candidates\csi300_weights\" + RawHash.ToLowerInvariant();
    public string AsOf => Data.GetProperty("asOf").GetString()!;
    public JsonElement[] Members => Data.GetProperty("members").EnumerateArray().ToArray();
    public static OfficialWeights? Load(string? code)
    {
        if (code is not ("000300" or "000300.CSI")) return null;
        try
        {
            bool failedRefresh = false;
            if (File.Exists(RuntimeFile))
            {
                try
                {
                    if (new FileInfo(RuntimeFile).Length > 262144) throw new JsonException("Oversized weights envelope");
                    return ParseProtected(File.ReadAllBytes(RuntimeFile));
                }
                catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException
                    or CryptographicException or FormatException or InvalidOperationException or KeyNotFoundException)
                { failedRefresh = true; }
            }
            var json = Path.Combine(DirectoryPath, "weights.json");
            var raw = Path.Combine(DirectoryPath, "000300closeweight.xls");
            if (new FileInfo(json).Length > 131072 || new FileInfo(raw).Length > 2097152) return null;
            var baseline = Parse(File.ReadAllBytes(json), File.ReadAllBytes(raw));
            return failedRefresh ? baseline with { CheckStatus = "刷新未通过核验 · 显示保留权重" } : baseline;
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException) { return null; }
    }
    internal static OfficialWeights ParseProtected(byte[] bytes)
    {
        if (bytes.Length is 0 or > 262144) throw new JsonException("Invalid envelope size");
        using var doc = JsonDocument.Parse(bytes);
        var root = doc.RootElement;
        if (root.EnumerateObject().Count() != 2 || root.GetProperty("schema").GetString() != "guanlan.weights-protected.v1")
            throw new JsonException("Invalid weights envelope");
        var plain = CurrentUserDpapi.Unprotect(Convert.FromBase64String(root.GetProperty("protectedPayloadBase64").GetString()!));
        return ParsePublished(plain, DateTimeOffset.UtcNow);
    }
    internal static OfficialWeights ParsePublished(byte[] bytes, DateTimeOffset now)
    {
        if (bytes.Length is 0 or > 131072) throw new JsonException("Invalid weights payload size");
        using var doc = JsonDocument.Parse(bytes);
        var body = doc.RootElement;
        if (body.GetProperty("schema").GetString() != "guanlan.weights-desktop.v1"
            || body.GetProperty("dailyWeights").GetBoolean()
            || !DateTimeOffset.TryParse(body.GetProperty("publishedAt").GetString(), out var published)
            || published > now.AddMinutes(5)) throw new JsonException("Invalid weights publication");
        var data = body.GetProperty("weights");
        var today = DateOnly.FromDateTime(now.ToOffset(TimeSpan.FromHours(8)).DateTime);
        if (data.GetProperty("schema").GetString() != "guanlan.reviewed-weights.v1"
            || data.GetProperty("indexCode").GetString() != "000300.CSI"
            || data.GetProperty("source").GetString() != SourceUrl
            || !DateOnly.TryParseExact(data.GetProperty("asOf").GetString(), "yyyy-MM-dd", out var day)
            || day < new DateOnly(2026,7,31) || day > today
            || !System.Text.RegularExpressions.Regex.IsMatch(data.GetProperty("sourceSha256").GetString() ?? "", "^[a-f0-9]{64}$"))
            throw new JsonException("Weights source mismatch");
        var members = data.GetProperty("members").EnumerateArray().ToArray();
        var codes = new HashSet<string>(StringComparer.Ordinal);
        if (members.Length != 300) throw new JsonException("Incomplete weights");
        foreach (var member in members)
        {
            string code = member.GetProperty("code").GetString() ?? "";
            string name = member.GetProperty("name").GetString() ?? "";
            double weight = member.GetProperty("weightPercent").GetDouble();
            if (!System.Text.RegularExpressions.Regex.IsMatch(code, "^[0-9]{6}$") || !codes.Add(code)
                || name.Length is 0 or > 64 || name.Trim() != name || name.Any(char.IsControl)
                || member.GetProperty("exchange").GetString() is not ("上海证券交易所" or "深圳证券交易所")
                || !double.IsFinite(weight) || weight <= 0 || weight > 100)
                throw new JsonException("Invalid weight member");
        }
        if (Math.Abs(members.Sum(m => m.GetProperty("weightPercent").GetDouble()) - 100) > .150000001)
            throw new JsonException("Weights total mismatch");
        var check = body.GetProperty("check");
        if (check.GetProperty("indexCode").GetString() != "000300.CSI"
            || check.GetProperty("mode").GetString() != "online" || check.GetProperty("dailyWeights").GetBoolean()
            || check.GetProperty("acceptedDate").GetString() != data.GetProperty("asOf").GetString()
            || !DateTimeOffset.TryParse(check.GetProperty("checkedAt").GetString(), out var at)
            || at > published || DateOnly.FromDateTime(at.ToOffset(TimeSpan.FromHours(8)).DateTime) < day)
            throw new JsonException("Invalid weights check");
        string status = check.GetProperty("status").GetString() switch
        {
            "updated" => "权重已更新", "unchanged" => "官方权重无变化",
            "review_backdated" => "来源日期倒退 · 保留旧版",
            "review_same_date_revision" => "同日修订待核验 · 保留旧版",
            "fetch_failed" => "官方检查失败 · 保留旧版",
            "source_validation_failed" => "来源校验失败 · 保留旧版",
            "artifact_store_failed" or "admission_failed" => "新版本保存失败 · 保留旧版",
            _ => throw new JsonException("Invalid weights check status")
        };
        if (check.GetProperty("status").GetString() is "updated" or "unchanged")
        {
            if (check.GetProperty("count").GetInt32() != 300
                || check.GetProperty("sourceDate").GetString() != data.GetProperty("asOf").GetString()
                || check.GetProperty("sourceSha256").GetString() != data.GetProperty("sourceSha256").GetString())
                throw new JsonException("Weights check/source mismatch");
        }
        if (now - at > TimeSpan.FromDays(2)) status = "检查记录已过期 · 显示保留权重";
        return new(data.Clone()) { CheckedAt = at, CheckStatus = status };
    }
    internal static OfficialWeights Parse(byte[] json, byte[] raw)
    {
        if (Convert.ToHexString(SHA256.HashData(json)) != ProjectionHash
            || Convert.ToHexString(SHA256.HashData(raw)) != RawHash)
            throw new JsonException("Unreviewed weights");
        using var doc = JsonDocument.Parse(json);
        var root = doc.RootElement;
        if (root.GetProperty("schema").GetString() != "guanlan.reviewed-weights.v1"
            || root.GetProperty("indexCode").GetString() != "000300.CSI"
            || root.GetProperty("asOf").GetString() != "2026-07-31"
            || root.GetProperty("sourceSha256").GetString() != RawHash.ToLowerInvariant())
            throw new JsonException("Weights identity mismatch");
        var members = root.GetProperty("members").EnumerateArray().ToArray();
        if (members.Length != 300 || members.Select(m => m.GetProperty("code").GetString()).Distinct().Count() != 300
            || members.Any(m => !double.IsFinite(m.GetProperty("weightPercent").GetDouble())
                || m.GetProperty("weightPercent").GetDouble() <= 0)
            || Math.Abs(members.Sum(m => m.GetProperty("weightPercent").GetDouble()) - 100) > .150000001)
            throw new JsonException("Incomplete weights");
        return new(root.Clone());
    }
}
