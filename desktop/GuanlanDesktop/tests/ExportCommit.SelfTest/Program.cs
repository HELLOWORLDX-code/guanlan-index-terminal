using GuanlanDesktop.Controls;

int checks = 0;
void Check(bool value, string message) { checks++; if (!value) throw new Exception(message); }
string root = Path.Combine(Path.GetTempPath(), "guanlan-export-commit-" + Guid.NewGuid().ToString("N"));
Directory.CreateDirectory(root);
try
{
    string final = Path.Combine(root, "chart.csv");
    File.WriteAllText(ChartExportCommit.DataStage(final), "daily-data");
    File.WriteAllText(ChartExportCommit.MetadataStage(final), "metadata");
    ChartExportCommit.Commit(final);
    Check(File.ReadAllText(final) == "daily-data", "data not committed");
    Check(File.ReadAllText(ChartExportCommit.MetadataPath(final)) == "metadata", "metadata not committed");
    Check(!File.Exists(ChartExportCommit.DataStage(final)) && !File.Exists(ChartExportCommit.MetadataStage(final)), "staging remained");

    string incomplete = Path.Combine(root, "incomplete.png");
    File.WriteAllText(ChartExportCommit.DataStage(incomplete), "pixels");
    try { ChartExportCommit.Commit(incomplete); throw new Exception("incomplete pair accepted"); }
    catch (IOException) { checks++; }
    ChartExportCommit.Cleanup(incomplete);
    Check(!File.Exists(incomplete) && !File.Exists(ChartExportCommit.MetadataPath(incomplete))
        && !File.Exists(ChartExportCommit.DataStage(incomplete)), "incomplete export not cleaned");

    string existing = Path.Combine(root, "existing.csv");
    File.WriteAllText(existing, "keep");
    File.WriteAllText(ChartExportCommit.DataStage(existing), "new");
    File.WriteAllText(ChartExportCommit.MetadataStage(existing), "new-meta");
    try { ChartExportCommit.Commit(existing); throw new Exception("existing export overwritten"); }
    catch (IOException) { checks++; }
    Check(File.ReadAllText(existing) == "keep", "existing export changed");
}
finally { Directory.Delete(root, recursive: true); }
Console.WriteLine($"PASS {checks} fail-closed export pair checks");
