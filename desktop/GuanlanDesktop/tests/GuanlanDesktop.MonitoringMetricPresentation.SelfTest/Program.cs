using GuanlanDesktop.Models;
using GuanlanDesktop.Services;

var verified = LocalRuntimeMetricObservationSnapshotResult.Verified(
    new Dictionary<string, IReadOnlyList<LocalRuntimeMetricObservation>>(StringComparer.Ordinal)
    {
        ["000300"] =
        [
            new("PB", "20260820", 1.45d, "monitoring_only"),
            new("PE", "20260820", 12.30d, "monitoring_only"),
            new("PE_TTM", "20260820", 12.12d, "monitoring_only"),
        ],
        ["000905"] =
        [
            new("PE", "20260820", 22.10d, "monitoring_only"),
            new("PB", "20260819", 1.80d, "monitoring_only"),
        ],
    });

var displayed = MonitoringMetricPresentation.Build(verified, "000300");
Assert(displayed.Contains("PE 12.30x", StringComparison.Ordinal), "authenticated PE is displayed as monitoring data");
Assert(displayed.Contains("PE_TTM 12.12x", StringComparison.Ordinal), "authenticated PE_TTM is displayed as monitoring data");
Assert(displayed.Contains("PB 1.45x", StringComparison.Ordinal), "authenticated PB is displayed as monitoring data");
Assert(displayed.Contains("2026-08-20", StringComparison.Ordinal), "shared authenticated date is displayed");
Assert(displayed.Contains("非正式估值", StringComparison.Ordinal), "monitoring values remain explicitly non-formal");
Assert(!displayed.Contains("评分", StringComparison.Ordinal), "monitoring values never manufacture a score");

var coverage = MonitoringMetricPresentation.BuildCoverageStatus(verified);
Assert(coverage.Contains("1 个身份 / 3 项", StringComparison.Ordinal), "coverage counts only entries whose authenticated observations share a date");
Assert(coverage.Contains("非正式估值", StringComparison.Ordinal), "coverage summary remains explicitly non-formal");

var inconsistentDate = MonitoringMetricPresentation.Build(verified, "000905");
Assert(inconsistentDate.Contains("不一致", StringComparison.Ordinal), "mixed metric dates fail closed");
Assert(!inconsistentDate.Contains("22.10", StringComparison.Ordinal), "mixed metric dates do not leak a partial value");

var restricted = MonitoringMetricPresentation.Build(LocalRuntimeMetricObservationSnapshotResult.Restricted(), "000300");
Assert(restricted.Contains("不展示数值", StringComparison.Ordinal), "unverified envelope hides all values");
Assert(MonitoringMetricPresentation.BuildCoverageStatus(LocalRuntimeMetricObservationSnapshotResult.Restricted()).Contains("未通过", StringComparison.Ordinal), "unverified envelope remains restricted in dashboard coverage");

var missing = MonitoringMetricPresentation.Build(verified, "399971");
Assert(missing.Contains("暂无", StringComparison.Ordinal), "absent identity does not borrow another identity's metric");

var prohibited = MonitoringMetricPresentation.Build(verified, "930903CSI");
Assert(prohibited.Contains("身份受限", StringComparison.Ordinal), "930903 remains prohibited even if a caller supplies observations");
Assert(!prohibited.Contains("12.30", StringComparison.Ordinal), "prohibited identity does not display a borrowed metric");

var entry = new LocalCatalogEntry("000300", "沪深300", "宽基指数", "已更新", "未开放", "已校验", "", "2026-08-20");
var row = new VerifiedCatalogBrowseRow(entry, "宽基指数", "保留历史覆盖");
var market = LocalMonitoringMarketSnapshotResult.Verified(new Dictionary<string, LocalMonitoringMarketPoint>(StringComparer.Ordinal)
{
    ["000300"] = new("20260820", 4000d, 3980d, (4000d - 3980d) / 3980d * 100d),
    ["000905"] = new("20260820", 6000d, 6060d, (6000d - 6060d) / 6060d * 100d),
});
var enriched = VerifiedCatalogMarketPresentation.Apply(row, market, verified);
Assert(enriched.CurrentPointText == "4,000.00" && enriched.ChangeText == "+0.50%", "catalog displays authenticated point and daily change");
Assert(enriched.PeText == "12.12x" && enriched.PbText == "1.45x", "catalog PE-TTM and PB match the shared market date");
Assert(enriched.ObservationDateText == "2026-08-20", "catalog values keep their own observation date");
Assert(enriched.AccessibleName == row.AccessibleName && enriched.ToString() == row.ToString(), "existing identity and virtualized accessibility summary remain compatible");

var cleared = VerifiedCatalogMarketPresentation.Apply(enriched, LocalMonitoringMarketSnapshotResult.Restricted(), verified);
Assert(cleared.CurrentPointText == "—" && cleared.ChangeText == "—" && cleared.PeText == "—" && cleared.PbText == "—" && cleared.ObservationDateText == "—", "restricted refresh clears previously displayed financial values");
var metricsRestricted = VerifiedCatalogMarketPresentation.Apply(enriched, market, LocalRuntimeMetricObservationSnapshotResult.Restricted());
Assert(metricsRestricted.CurrentPointText == "4,000.00" && metricsRestricted.PeText == "—" && metricsRestricted.PbText == "—", "restricted metrics do not hide a separately authenticated market point");
var mixedDates = VerifiedCatalogMarketPresentation.Apply(row with { Entry = entry with { CanonicalId = "000905" } }, market, verified);
Assert(mixedDates.CurrentPointText == "6,000.00" && mixedDates.PeText == "—" && mixedDates.PbText == "—", "mixed-date metrics never appear beside a current price");
var missingIdentity = VerifiedCatalogMarketPresentation.Apply(row with { Entry = entry with { CanonicalId = "399971" } }, market, verified);
Assert(missingIdentity.CurrentPointText == "—" && missingIdentity.PeText == "—", "catalog never borrows another identity's values");
var staticOnly = LocalRuntimeMetricObservationSnapshotResult.Verified(new Dictionary<string, IReadOnlyList<LocalRuntimeMetricObservation>>(StringComparer.Ordinal)
{
    ["000300"] = [new("PE", "20260820", 12.30d, "monitoring_only")],
});
Assert(VerifiedCatalogMarketPresentation.Apply(row, market, staticOnly).PeText == "—", "PE static is not silently substituted for PE-TTM");

Console.WriteLine("PASS: Runtime and catalog monitoring metric presentation remain dated, identity-bound, and non-formal.");

static void Assert(bool condition, string message)
{
    if (!condition) throw new InvalidOperationException("FAIL: " + message);
    Console.WriteLine("PASS: " + message);
}
