using GuanlanDesktop.Services;
var root = Path.Combine(Path.GetTempPath(), "guanlan-anchor-change-"+Guid.NewGuid().ToString("N"));
Directory.CreateDirectory(root);
void Check(bool condition) { if (!condition) throw new Exception("anchor change test failed"); }
Check(RetainedHistorySnapshotVersion.Read(root)=="unavailable");
var first=Path.Combine(root,"local-catalog-history-trust-anchor.json");
var second=Path.Combine(root,"local-history-coverage-trust-anchor.json");
var manifestPaths = new[] { "catalog_history_snapshot/catalog-history-manifest.json", "history_coverage_snapshot/history-coverage-manifest.json" }.Select(name => Path.Combine(root, name)).ToArray();
foreach (var path in manifestPaths)
{
    Directory.CreateDirectory(Path.GetDirectoryName(path)!);
    File.WriteAllText(path,"{\"expiresAt\":\"2099-01-01T00:00:00Z\"}");
}
File.WriteAllText(first,"one");
Check(RetainedHistorySnapshotVersion.Read(root)=="unavailable");
File.WriteAllText(second,"two");
var initial=RetainedHistorySnapshotVersion.Read(root);
Check(initial!="unavailable");
Check(initial==RetainedHistorySnapshotVersion.Read(root));
Check(RetainedHistorySnapshotVersion.Read(root, DateTimeOffset.Parse("2099-01-01T00:00:00Z"))=="unavailable");
Check(RetainedHistorySnapshotVersion.Read(root, DateTimeOffset.Parse("2098-12-31T23:59:59Z"))==initial);
File.WriteAllText(first,"new");
Check(initial!=RetainedHistorySnapshotVersion.Read(root));
File.WriteAllBytes(second,new byte[65537]);
Check(RetainedHistorySnapshotVersion.Read(root)=="unavailable");
File.WriteAllText(second,"");
Check(RetainedHistorySnapshotVersion.Read(root)=="unavailable");
foreach (var path in manifestPaths) { File.Delete(path); Directory.Delete(Path.GetDirectoryName(path)!); }
File.Delete(first); File.Delete(second); Directory.Delete(root);
Console.WriteLine("9 anchor-change and expiry checks passed; no UI or production writes.");
