using GuanlanDesktop.Models;

namespace GuanlanDesktop.Services;

// Plain immutable snapshot transfer: no XAML objects or bound state on the worker.
internal sealed record DesktopStartupSnapshot(
    LocalCatalogSnapshotResult Catalog,
    IReadOnlySet<string> AllowedIds,
    LocalMonitoringStatusSnapshotResult Status,
    LocalMonitoringMarketSnapshotResult Market,
    LocalMonitoringAuditResult Audit,
    LocalMonitoringAuditCheckpointResult Checkpoint,
    LocalHistoricalPriceSnapshot History,
    LocalHistoricalCoverageSnapshot HistoryCoverage,
    LocalMetricSourceAdmissionResult Admission,
    LocalMetricCoverageSnapshot MetricCoverage,
    LocalRetainedMetricObservationSnapshotResult RetainedMetrics,
    LocalRuntimeMetricObservationSnapshotResult RuntimeMetrics,
    LocalRetainedMetricAuditSnapshot MetricAudit,
    LocalResearchEvidenceSnapshot Research,
    LocalCandidateCollectionStatus Candidates,
    string? HistoryVersion)
{
    public static DesktopStartupSnapshot Read()
    {
        var catalog = new LocalCatalogSnapshotReader().ReadConfiguredSnapshot();
        // Prime immutable, hash-verified model registries off the UI thread too.
        _ = AssessmentModelRegistry.ConfiguredModelCount;
        _ = AssessmentRoutingPolicy.ConfiguredExactRouteCount;
        var allowed = catalog.IsVerifiedRestrictedCatalog
            ? catalog.Entries.Select(x => x.CanonicalId)
                .Where(id => !id.Contains("930903", StringComparison.Ordinal))
                .ToHashSet(StringComparer.Ordinal)
            : new HashSet<string>(StringComparer.Ordinal);
        var status = allowed.Count > 0
            ? new LocalMonitoringStatusSnapshotReader().ReadConfiguredSnapshot(allowed)
            : LocalMonitoringStatusSnapshotResult.Unavailable();
        var market = allowed.Count > 0
            ? new LocalMonitoringMarketSnapshotReader().ReadConfiguredSnapshot(allowed)
            : LocalMonitoringMarketSnapshotResult.Unavailable();
        var versionBefore = RetainedHistorySnapshotVersion.ReadConfigured();
        var catalogHistory = allowed.Count > 0
            ? new LocalCatalogHistoricalPriceSnapshotReader().ReadConfiguredSnapshot(allowed)
            : LocalHistoricalPriceSnapshot.Restricted();
        var history = catalogHistory.IsVerified ? catalogHistory
            : new LocalHistoricalPriceSnapshotReader().ReadConfiguredSnapshot();
        var historyCoverage = new LocalHistoricalCoverageSnapshotReader().ReadConfiguredSnapshot();
        var versionAfter = RetainedHistorySnapshotVersion.ReadConfigured();
        var runtimeCoverage = allowed.Count > 0
            ? new LocalRuntimeMetricCoverageSnapshotReader().ReadConfiguredSnapshot(allowed)
            : LocalRuntimeMetricCoverageReadResult.Unavailable();
        return new(catalog, allowed, status, market,
            new LocalMonitoringAuditReader().ReadConfiguredAudit(),
            new LocalMonitoringAuditCheckpointReader().ReadConfiguredCheckpoint(),
            history, historyCoverage,
            new LocalMetricSourceAdmissionReader().ReadConfigured(allowed),
            runtimeCoverage.State == LocalRuntimeMetricCoverageState.Unavailable
                ? new LocalMetricCoverageSnapshotReader().ReadConfiguredSnapshot() : runtimeCoverage.Snapshot,
            allowed.Count > 0 ? new LocalRetainedMetricObservationSnapshotReader().ReadConfiguredSnapshot(allowed)
                : LocalRetainedMetricObservationSnapshotResult.Unavailable(),
            allowed.Count > 0 ? new LocalRuntimeMetricObservationSnapshotReader().ReadConfiguredSnapshot(allowed)
                : LocalRuntimeMetricObservationSnapshotResult.Unavailable(),
            new LocalRetainedMetricAuditReader().ReadConfiguredSnapshot(allowed),
            new LocalResearchEvidenceSnapshotReader().ReadConfiguredSnapshot(allowed),
            new LocalCandidateCollectionStatusReader().ReadConfiguredStatus(),
            catalogHistory.IsVerified && historyCoverage.IsVerified && versionBefore != "unavailable"
                && versionBefore == versionAfter ? versionAfter : null);
    }
}
