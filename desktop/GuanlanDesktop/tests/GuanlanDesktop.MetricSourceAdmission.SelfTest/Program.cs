using GuanlanDesktop.Services;

var sourceContract = @"E:\观澜指数估值软件\guanlan\data\index_dailybasic_metrics_admission.v1.json";
var allowed = new HashSet<string>(StringComparer.Ordinal)
{ "000300", "000905", "000016", "000001", "399001", "399005", "399006", "000922", "H30269", "399971" };
var reader = new LocalMetricSourceAdmissionReader();
var valid = reader.Read(sourceContract, allowed);
Assert(valid.IsVerified, "reviewed basic-metric admission contract is accepted");
Assert(valid.CandidateCanonicalIds.SetEquals(new HashSet<string>(StringComparer.Ordinal)
    { "000300", "000905" }),
    "the two reviewed dailybasic candidates are exposed with exact desktop identities");
Assert(valid.IsCandidate("000300"), "CSI 300 candidate state is available without values");
Assert(!valid.IsCandidate("399006"), "ChiNext retained history is not mistaken for live metric admission");
Assert(!valid.IsCandidate("000922"), "dividend index is not falsely given a broad-market metric route");
Assert(!valid.StatusText.Contains("PE", StringComparison.Ordinal), "status text contains no metric value or valuation claim");

var incompleteAllowList = reader.Read(sourceContract, new HashSet<string>(StringComparer.Ordinal)
    { "000300" });
Assert(!incompleteAllowList.IsVerified, "missing a reviewed candidate identity fails closed");

var prohibitedAllowList = reader.Read(sourceContract, new HashSet<string>(StringComparer.Ordinal) { "000300", "000905", "930903CSI" });
Assert(!prohibitedAllowList.IsVerified, "930903 cannot enter a source-admission allow-list");

var testRoot = Path.Combine(Path.GetTempPath(), "guanlan-metric-source-admission-" + Guid.NewGuid().ToString("N"));
Directory.CreateDirectory(testRoot);
try
{
    var tampered = Path.Combine(testRoot, "admission.json");
    File.Copy(sourceContract, tampered);
    File.AppendAllText(tampered, " ");
    Assert(!reader.Read(tampered, allowed).IsVerified, "byte-level contract tampering is rejected before display");
}
finally
{
    Directory.Delete(testRoot, recursive: true);
}

Console.WriteLine("PASS: Local metric source admission reader fail-closed self-test.");

static void Assert(bool condition, string message)
{
    if (!condition) throw new InvalidOperationException("FAIL: " + message);
    Console.WriteLine("PASS: " + message);
}
