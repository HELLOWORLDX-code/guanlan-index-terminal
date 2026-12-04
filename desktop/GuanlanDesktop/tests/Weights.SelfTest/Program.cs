using GuanlanDesktop.Services;
using System.Text.Json;

int checks = 0;
void Check(bool condition) { checks++; if (!condition) throw new Exception($"Check {checks} failed"); }
var weights = OfficialWeights.Load("000300")!;
Check(weights is not null);
Check(weights!.AsOf == "2026-08-31");
Check(weights.Members.Length == 300);
Check(Math.Abs(weights.Members.Sum(m => m.GetProperty("weightPercent").GetDouble()) - 100.0) < 1e-8);
Check(Math.Abs(weights.Members.Take(10).Sum(m => m.GetProperty("weightPercent").GetDouble()) - 23.18) < 1e-8);
Check(OfficialWeights.Load("000905") is null);
Check(OfficialWeights.Load("930903") is null);
Check(OfficialWeights.Load("000300.CSI") is not null);
var json = File.ReadAllBytes(Path.Combine(OfficialWeights.DirectoryPath, "weights.json"));
var raw = File.ReadAllBytes(Path.Combine(OfficialWeights.DirectoryPath, "000300closeweight.xls"));
foreach (bool changeJson in new[] { true, false })
{
    var j = (byte[])json.Clone(); var r = (byte[])raw.Clone();
    if (changeJson) j[5] ^= 1; else r[5] ^= 1;
    bool rejected = false;
    try { OfficialWeights.Parse(j, r); } catch (JsonException) { rejected = true; }
    Check(rejected);
}
Console.WriteLine($"PASS {checks} checks: real 300-member weights, date, sum, top ten, identity and tampering");
