using System.Text.Json;

namespace GuanlanDesktop.Services;

/// <summary>
/// Defines the narrow desktop-to-local-importer protocol for reviewed product
/// and constituent evidence.  It accepts only a simple file name in the
/// controlled inbox, builds no shell command, and maps every importer result
/// to fixed UI copy.  It never reads a credential, provider response, SQLite
/// file, or source artifact itself.
/// </summary>
public static class LocalResearchEvidenceImportGateway
{
    public const string InboxDirectory = @"E:\观澜指数估值软件\guanlan\data\research_evidence_inbox";
    public const string PythonPath = @"E:\观澜指数估值软件\guanlan\runtime\python\python.exe";
    public const string ImporterPath = @"E:\观澜指数估值软件\guanlan\tools\import_local_research_evidence.py";
    public const string SnapshotRefresherPath = @"E:\观澜指数估值软件\guanlan\tools\refresh_local_research_evidence_snapshot.py";
    private const int MaximumOutputCharacters = 2_048;

    public static bool TryCreateCommand(string? fileName, bool apply, out LocalResearchEvidenceImportCommand command)
    {
        command = default!;
        var name = fileName?.Trim() ?? string.Empty;
        if (name.Length is 0 or > 128
            || !name.EndsWith(".json", StringComparison.OrdinalIgnoreCase)
            || Path.GetFileName(name) != name
            || name.Contains("..", StringComparison.Ordinal)
            || name.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0)
        {
            return false;
        }

        try
        {
            var fullInbox = Path.GetFullPath(InboxDirectory);
            var evidencePath = Path.GetFullPath(Path.Combine(fullInbox, name));
            var relative = Path.GetRelativePath(fullInbox, evidencePath);
            if (Path.IsPathRooted(relative) || relative.StartsWith("..", StringComparison.Ordinal) || !string.Equals(Path.GetFileName(evidencePath), name, StringComparison.Ordinal))
            {
                return false;
            }
            command = new LocalResearchEvidenceImportCommand(evidencePath, apply);
            return true;
        }
        catch (ArgumentException)
        {
            return false;
        }
    }

    public static LocalResearchEvidenceImportResult ParseResult(string? standardOutput, bool apply)
    {
        if (string.IsNullOrWhiteSpace(standardOutput) || standardOutput.Length > MaximumOutputCharacters)
        {
            return LocalResearchEvidenceImportResult.Restricted();
        }

        try
        {
            using var document = JsonDocument.Parse(standardOutput);
            var root = document.RootElement;
            var expected = apply
                ? new[] { "status", "monitoring_only", "formal_valuation", "productCount", "constituentCount", "desktopResearchEvidenceSnapshot" }
                : new[] { "status", "monitoring_only", "formal_valuation", "productCount", "constituentCount" };
            if (root.ValueKind != JsonValueKind.Object
                || !root.EnumerateObject().Select(property => property.Name).Order(StringComparer.Ordinal).SequenceEqual(expected.Order(StringComparer.Ordinal), StringComparer.Ordinal)
                || !root.TryGetProperty("status", out var statusElement)
                || !root.TryGetProperty("monitoring_only", out var monitoringOnlyElement)
                || !root.TryGetProperty("formal_valuation", out var formalElement)
                || !root.TryGetProperty("productCount", out var productElement)
                || !root.TryGetProperty("constituentCount", out var constituentElement)
                || statusElement.ValueKind != JsonValueKind.String
                || monitoringOnlyElement.ValueKind != JsonValueKind.True
                || formalElement.ValueKind != JsonValueKind.String
                || !string.Equals(formalElement.GetString(), "disabled", StringComparison.Ordinal)
                || !productElement.TryGetInt32(out var productCount)
                || !constituentElement.TryGetInt32(out var constituentCount)
                || productCount is < 0 or > 598
                || constituentCount is < 0 or > 10_000)
            {
                return LocalResearchEvidenceImportResult.Restricted();
            }

            var expectedStatus = apply ? "written" : "ready";
            if (!string.Equals(statusElement.GetString(), expectedStatus, StringComparison.Ordinal))
            {
                return LocalResearchEvidenceImportResult.Restricted();
            }
            if (apply
                && (!root.TryGetProperty("desktopResearchEvidenceSnapshot", out var snapshotElement)
                    || snapshotElement.ValueKind != JsonValueKind.String
                    || (snapshotElement.GetString() is not "written" and not "unavailable")))
            {
                return LocalResearchEvidenceImportResult.Restricted();
            }

            return new LocalResearchEvidenceImportResult(
                IsAccepted: true,
                ProductCount: productCount,
                ConstituentCount: constituentCount,
                SnapshotPublished: !apply || string.Equals(root.GetProperty("desktopResearchEvidenceSnapshot").GetString(), "written", StringComparison.Ordinal));
        }
        catch (JsonException)
        {
            return LocalResearchEvidenceImportResult.Restricted();
        }
    }

    /// <summary>
    /// Accepts only the fixed, local-only result contract of the snapshot
    /// recovery tool. A recovery can rebuild a desktop projection but cannot
    /// import source data or turn on formal valuation.
    /// </summary>
    public static bool IsAcceptedSnapshotRefreshResult(string? standardOutput)
    {
        if (string.IsNullOrWhiteSpace(standardOutput) || standardOutput.Length > MaximumOutputCharacters)
        {
            return false;
        }

        try
        {
            using var document = JsonDocument.Parse(standardOutput);
            var root = document.RootElement;
            var expected = new[] { "status", "monitoring_only", "formal_valuation", "desktopResearchEvidenceSnapshot" };
            return root.ValueKind == JsonValueKind.Object
                && root.EnumerateObject().Select(property => property.Name).Order(StringComparer.Ordinal).SequenceEqual(expected.Order(StringComparer.Ordinal), StringComparer.Ordinal)
                && root.TryGetProperty("status", out var status)
                && root.TryGetProperty("monitoring_only", out var monitoringOnly)
                && root.TryGetProperty("formal_valuation", out var formalValuation)
                && root.TryGetProperty("desktopResearchEvidenceSnapshot", out var snapshot)
                && status.ValueKind == JsonValueKind.String
                && string.Equals(status.GetString(), "written", StringComparison.Ordinal)
                && monitoringOnly.ValueKind == JsonValueKind.True
                && formalValuation.ValueKind == JsonValueKind.String
                && string.Equals(formalValuation.GetString(), "disabled", StringComparison.Ordinal)
                && snapshot.ValueKind == JsonValueKind.String
                && string.Equals(snapshot.GetString(), "written", StringComparison.Ordinal);
        }
        catch (JsonException)
        {
            return false;
        }
    }
}

public sealed record LocalResearchEvidenceImportCommand(string EvidencePath, bool Apply);

public sealed record LocalResearchEvidenceImportResult(bool IsAccepted, int ProductCount, int ConstituentCount, bool SnapshotPublished)
{
    public static LocalResearchEvidenceImportResult Restricted() => new(false, 0, 0, false);
}
