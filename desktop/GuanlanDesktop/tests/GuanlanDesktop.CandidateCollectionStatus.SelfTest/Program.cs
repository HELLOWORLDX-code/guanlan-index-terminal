using System.Security.Cryptography;
using System.Text.Json;
using GuanlanDesktop.Models;
using GuanlanDesktop.Services;

if (args.Length == 1 && string.Equals(args[0], "--configured-status-probe", StringComparison.Ordinal))
{
    var configured = new LocalCandidateCollectionStatusReader().ReadConfiguredStatus();
    Console.WriteLine($"CONFIGURED_CANDIDATE_STATE={configured.State}");
    Console.WriteLine($"CONFIGURED_CANDIDATE_ARTIFACTS={configured.ArtifactCount}");
    if (configured.State != LocalCandidateCollectionState.PartialRestricted || configured.ArtifactCount < 1)
    {
        throw new InvalidOperationException("Configured candidate status must remain partial/restricted until reviewed evidence is admitted.");
    }
    return;
}

var root = Path.Combine(Path.GetTempPath(), $"guanlan-candidate-status-{Guid.NewGuid():N}");
Directory.CreateDirectory(root);

try
{
    const string artifactName = "tushare-stock_basic-listed-20260824-0123456789abcdef.json";
    var artifactPath = Path.Combine(root, artifactName);
    File.WriteAllText(artifactPath, "{\"rows\":[\"candidate-only\"]}");
    var digest = Convert.ToHexString(SHA256.HashData(File.ReadAllBytes(artifactPath)));
    var summaryPath = Path.Combine(root, "collection-20260824-fedcba9876543210.json");
    WriteSummary(summaryPath, artifactName, digest, "disabled", "partial_restricted");

    var reader = new LocalCandidateCollectionStatusReader();
    var accepted = reader.Read(root);
    Assert(accepted.State == LocalCandidateCollectionState.PartialRestricted, "valid partial candidate cache is projected as restricted candidate state");
    Assert(accepted.ArtifactCount == 1 && accepted.StatusText.Contains("ETF 基础资料接口当前受限", StringComparison.Ordinal), "status exposes only a fixed endpoint restriction");
    Assert(!accepted.StatusText.Contains("candidate-only", StringComparison.Ordinal), "raw candidate content never enters status text");
    Assert(accepted.StatusText.Contains("未进入产品映射、成分透视或正式估值", StringComparison.Ordinal), "candidate cache cannot enable reviewed evidence or valuation");

    WriteSummary(summaryPath, artifactName, new string('0', 64), "disabled", "partial_restricted");
    Assert(reader.Read(root).State == LocalCandidateCollectionState.Restricted, "digest mismatch fails closed");

    WriteSummary(summaryPath, artifactName, digest, "enabled", "partial_restricted");
    Assert(reader.Read(root).State == LocalCandidateCollectionState.Restricted, "formal valuation permission is rejected");

    WriteSummary(summaryPath, artifactName, digest, "disabled", "complete_candidate_set", includeEndpoint: true);
    Assert(reader.Read(root).State == LocalCandidateCollectionState.Restricted, "complete candidate state with a restricted endpoint is rejected");

    Console.WriteLine("PASS: Local candidate-collection status reader fail-closed self-test.");
}
finally
{
    Directory.Delete(root, recursive: true);
}

static void WriteSummary(string path, string artifactName, string digest, string formalValuation, string collectionState, bool includeEndpoint = true)
{
    var document = new Dictionary<string, object?>
    {
        ["schema"] = "guanlan.local-research-candidate-collection.v1",
        ["asOfDate"] = "20260824",
        ["indexWeightWindow"] = new Dictionary<string, object?> { ["startDate"] = "20260801", ["endDate"] = "20260831" },
        ["collectionState"] = collectionState,
        ["monitoringOnly"] = true,
        ["formalValuation"] = formalValuation,
        ["databaseWrite"] = false,
        ["desktopPublish"] = false,
        ["artifacts"] = new[]
        {
            new Dictionary<string, object?>
            {
                ["file"] = artifactName,
                ["api"] = "stock_basic",
                ["scope"] = "listed",
                ["sha256"] = digest,
                ["rowCount"] = 1,
                ["fields"] = new[] { "ts_code", "name", "industry", "list_date" },
            },
        },
        ["restrictedEndpoints"] = includeEndpoint
            ? new[] { new Dictionary<string, object?> { ["api"] = "etf_basic", ["scope"] = "listed", ["errorCode"] = "etf_basic_provider_rejected_request" } }
            : [],
        ["restriction"] = "仅供本机候选核验；不得导入正式证据、不得推荐产品、不得形成估值结论。",
    };
    File.WriteAllText(path, JsonSerializer.Serialize(document));
}

static void Assert(bool condition, string description)
{
    if (!condition) throw new InvalidOperationException(description);
    Console.WriteLine($"PASS: {description}");
}
