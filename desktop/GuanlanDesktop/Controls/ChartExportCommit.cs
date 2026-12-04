namespace GuanlanDesktop.Controls;

/// <summary>Commits one export and its evidence sidecar as a fail-closed pair.</summary>
internal static class ChartExportCommit
{
    internal static string DataStage(string finalPath) => finalPath + ".partial";
    internal static string MetadataPath(string finalPath) => finalPath + ".metadata.json";
    internal static string MetadataStage(string finalPath) => MetadataPath(finalPath) + ".partial";

    internal static void Commit(string finalPath)
    {
        string dataStage = DataStage(finalPath), metadataStage = MetadataStage(finalPath);
        string metadata = MetadataPath(finalPath);
        if (File.Exists(finalPath) || File.Exists(metadata))
            throw new IOException("export_target_already_exists");
        if (!Nonempty(dataStage) || !Nonempty(metadataStage))
            throw new IOException("export_stage_incomplete");
        try
        {
            File.Move(dataStage, finalPath);
            File.Move(metadataStage, metadata);
        }
        catch
        {
            DeleteIfPresent(finalPath);
            DeleteIfPresent(metadata);
            throw;
        }
        finally
        {
            DeleteIfPresent(dataStage);
            DeleteIfPresent(metadataStage);
        }
    }

    internal static void Cleanup(string? finalPath)
    {
        if (string.IsNullOrWhiteSpace(finalPath)) return;
        DeleteIfPresent(DataStage(finalPath));
        DeleteIfPresent(MetadataStage(finalPath));
        DeleteIfPresent(finalPath);
        DeleteIfPresent(MetadataPath(finalPath));
    }

    private static bool Nonempty(string path)
    {
        try { return new FileInfo(path).Length > 0; }
        catch (IOException) { return false; }
    }

    private static void DeleteIfPresent(string path)
    {
        try { if (File.Exists(path)) File.Delete(path); }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
    }
}
