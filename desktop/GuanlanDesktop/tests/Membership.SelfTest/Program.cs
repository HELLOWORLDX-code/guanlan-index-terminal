using System.Text.Json;
using GuanlanDesktop.Services;
int passed = 0;
void Check(bool ok, string label) { if (!ok) throw new Exception(label); passed++; Console.WriteLine("PASS " + label); }
var json = File.ReadAllBytes(Path.Combine(OfficialMembership.Folder, "membership.json"));
var xls = File.ReadAllBytes(Path.Combine(OfficialMembership.Folder, "000300cons.xls"));
var data = OfficialMembership.Parse(json, xls);
Check(data.Members.Length == 300, "full membership count");
Check(data.Members.Select(m => m.GetProperty("code").GetString()).Distinct().Count() == 300, "300 unique codes");
Check(data.AsOf == "2026-08-28", "source date not today");
Check(data.Members[0].GetProperty("code").GetString() == "000001", "leading zeros preserved");
Check(data.Members[0].GetProperty("name").GetString() == "平安银行", "Chinese source text retained");
Check(data.Members.All(m => !m.TryGetProperty("weight", out _) && !m.TryGetProperty("sector", out _)), "no invented weights or sectors");
Check(OfficialMembership.Load("000905") is null && OfficialMembership.Load(null) is null, "no cross-index fallback");
var bad = json.ToArray(); bad[10] ^= 1;
try { OfficialMembership.Parse(bad, xls); throw new Exception("Accepted changed JSON"); } catch(JsonException) { passed++; }
bad = xls.ToArray(); bad[10] ^= 1;
try { OfficialMembership.Parse(json, bad); throw new Exception("Accepted changed XLS"); } catch(JsonException) { passed++; }
Console.WriteLine($"{passed} membership checks passed");
var member = JsonSerializer.Deserialize<System.Text.Json.Nodes.JsonObject>(json)!;
byte[] Published(System.Text.Json.Nodes.JsonObject? replacement = null, string mode = "online", string status = "unchanged") =>
    JsonSerializer.SerializeToUtf8Bytes(new { schema = "guanlan.membership-desktop.v1", publishedAt = "2026-08-31T05:00:00+00:00",
        membership = replacement ?? member, check = new { checkedAt = "2026-08-31T12:00:00+08:00", mode, status } });
var now = DateTimeOffset.Parse("2026-08-31T06:00:00+00:00");
var live = OfficialMembership.ParsePublished(Published(), now);
Check(live.AsOf == "2026-08-28" && live.CheckedAt?.Day == 31, "check date separate from source date");
Check(live.CheckStatus == "名单无变化", "Chinese unchanged status");
Check(OfficialMembership.ParsePublished(Published(status:"updated"),now).CheckStatus == "名单已更新", "updated status supported");
Check(OfficialMembership.ParsePublished(Published(status:"admission_failed"),now).CheckStatus == "新名单入库失败 · 保留旧版", "admission failure status supported");
Check(OfficialMembership.ParsePublished(Published(mode:"local_file"),now).CheckStatus.StartsWith("本地核验"), "local check not official check");
Check(OfficialMembership.ParsePublished(Published(status:"fetch_failed"),now).Members.Length == 300, "failed check retains membership");
Check(OfficialMembership.ParsePublished(Published(),now.AddDays(3)).CheckStatus == "检查记录已过期", "stale check visible");
void Reject(System.Text.Json.Nodes.JsonObject modified, string name)
{
    try { OfficialMembership.ParsePublished(Published(modified), now); throw new Exception(name); }
    catch(JsonException) { passed++; Console.WriteLine("PASS " + name); }
}
var future = (System.Text.Json.Nodes.JsonObject)member.DeepClone(); future["asOf"]="2026-09-01"; Reject(future,"future source rejected");
var wrong = (System.Text.Json.Nodes.JsonObject)member.DeepClone(); wrong["code"]="000905.CSI"; Reject(wrong,"wrong identity rejected");
var dup = (System.Text.Json.Nodes.JsonObject)member.DeepClone(); dup["members"]![1]!["code"]=dup["members"]![0]!["code"]!.GetValue<string>(); Reject(dup,"duplicate code rejected");
var partial = (System.Text.Json.Nodes.JsonObject)member.DeepClone(); partial["members"]!.AsArray().RemoveAt(0); Reject(partial,"partial list rejected");
var extra = (System.Text.Json.Nodes.JsonObject)member.DeepClone(); extra["members"]![0]!["weight"]=1; Reject(extra,"unadmitted weight rejected");
var protectedPayload = JsonSerializer.SerializeToUtf8Bytes(new { schema="guanlan.membership-desktop.v1",
    publishedAt=DateTimeOffset.UtcNow.ToString("O"), membership=member, check=(object?)null });
var protectedData = CurrentUserDpapi.Protect(protectedPayload);
byte[] Wrap(byte[] cipher) => JsonSerializer.SerializeToUtf8Bytes(new {schema="guanlan.membership-protected.v1",protectedPayloadBase64=Convert.ToBase64String(cipher)});
Check(OfficialMembership.ParseProtected(Wrap(protectedData)).Members.Length==300,"DPAPI roundtrip");
protectedData[^1]^=1;
try { OfficialMembership.ParseProtected(Wrap(protectedData)); throw new Exception("tamper accepted"); }
catch(System.Security.Cryptography.CryptographicException) { passed++; }
Console.WriteLine($"{passed} total membership checks passed");
if (File.Exists(OfficialMembership.RuntimeFile))
{
    var actual = OfficialMembership.ParseProtected(File.ReadAllBytes(OfficialMembership.RuntimeFile));
    var expectedMembers = member["members"]!.AsArray()
        .Select(item => (item!["code"]!.GetValue<string>(), item["name"]!.GetValue<string>(), item["exchange"]!.GetValue<string>()))
        .ToArray();
    var actualMembers = actual.Members
        .Select(item => (item.GetProperty("code").GetString()!, item.GetProperty("name").GetString()!, item.GetProperty("exchange").GetString()!))
        .ToArray();
    Check(DateOnly.Parse(actual.AsOf) >= DateOnly.Parse(member["asOf"]!.GetValue<string>())
          && actualMembers.SequenceEqual(expectedMembers),
        "production Python projection retains or advances the reviewed membership semantically");
    Check(actual.CheckedAt is not null, "production check timestamp is readable");
    Check(OfficialMembership.Load("000300")?.CheckedAt == actual.CheckedAt, "production loader selects protected snapshot");
}
Console.WriteLine($"{passed} checks including deployed snapshot passed");
