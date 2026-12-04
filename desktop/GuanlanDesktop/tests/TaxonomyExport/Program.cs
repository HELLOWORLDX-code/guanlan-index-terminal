using System.Security.Cryptography;
using System.Text.Json;
using GuanlanDesktop.Models;
using GuanlanDesktop.Services;

// Generate a reproducible classification artifact using the actual desktop code,
// not a second implementation of its token rules. No financial data are exported.
if (args.Length != 3) throw new ArgumentException("catalogue, taxonomy source, output paths required");
var bytes = File.ReadAllBytes(args[0]);
var source = File.ReadAllBytes(args[1]);
using var doc = JsonDocument.Parse(bytes.AsMemory(bytes.Length >= 3 && bytes[0] == 0xef ? 3 : 0));
var categories = new SortedDictionary<string,string>(StringComparer.Ordinal);
foreach (var row in doc.RootElement.GetProperty("catalog").EnumerateArray())
{
    var id = row.GetProperty("canonicalId").GetString()!;
    if (id.Contains("930903",StringComparison.Ordinal)) continue;
    var entry = new LocalCatalogEntry(id, row.GetProperty("displayName").GetString()!,
        row.GetProperty("category").GetString() ?? "", "", "", "", "");
    categories.Add(id, VerifiedCatalogResearchTaxonomy.ResolveCategory(entry));
}
var artifact = new { schema="guanlan.research-taxonomy-projection.v1",
    catalogSha256=Convert.ToHexString(SHA256.HashData(bytes)).ToLowerInvariant(),
    taxonomySha256=Convert.ToHexString(SHA256.HashData(source)).ToLowerInvariant(), categories };
var result = JsonSerializer.SerializeToUtf8Bytes(artifact, new JsonSerializerOptions { WriteIndented=true });
File.WriteAllBytes(args[2],result);
Console.WriteLine($"Projected {categories.Count} identities; SHA256 {Convert.ToHexString(SHA256.HashData(result))}");
