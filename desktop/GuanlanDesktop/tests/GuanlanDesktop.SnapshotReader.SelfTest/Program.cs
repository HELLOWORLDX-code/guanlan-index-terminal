using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using GuanlanDesktop.Models;
using GuanlanDesktop.Services;

var testRoot = Path.Combine(Path.GetTempPath(), $"guanlan-snapshot-reader-{Guid.NewGuid():N}");
Directory.CreateDirectory(testRoot);

try
{
    var reader = new LocalCatalogSnapshotReader();
    var snapshotPath = Path.Combine(testRoot, "catalog.snapshot.json");
    var manifestPath = Path.Combine(testRoot, "snapshot-manifest.json");
    var anchorPath = Path.Combine(testRoot, "trust-anchor.json");

    WriteValidSnapshot(snapshotPath, includeUnexpectedMarketField: true, valuationState: "restricted", duplicateCanonicalId: false);
    WriteManifestAndAnchor(snapshotPath, manifestPath, anchorPath, DateTimeOffset.UtcNow.AddHours(1));
    var verified = reader.Read(testRoot, anchorPath);
    Assert(verified.State == LocalCatalogSnapshotState.VerifiedRestrictedCatalog, "valid UTF-8 BOM restricted catalog is accepted");
    Assert(verified.Entries.Count == 1, "only catalog entry is exposed");
    Assert(verified.Entries[0].DisplayName == "测试指数", "identity display is retained");
    Assert(verified.Entries[0].ValuationText == "受限", "valuation state remains restricted");

    WriteValidSnapshot(
        snapshotPath,
        includeUnexpectedMarketField: false,
        valuationState: "pending_validation",
        duplicateCanonicalId: false,
        canonicalId: "000300CAD13CSI",
        monitoringState: "waiting",
        sourceState: "pending",
        reasonCode: "historical_monitoring_audit_pending");
    WriteManifestAndAnchor(snapshotPath, manifestPath, anchorPath, DateTimeOffset.UtcNow.AddHours(1));
    var legacyCatalogEntry = reader.Read(testRoot, anchorPath);
    Assert(legacyCatalogEntry.State == LocalCatalogSnapshotState.VerifiedRestrictedCatalog, "legacy provider-suffixed identity is accepted as a restricted catalog entry");
    Assert(legacyCatalogEntry.Entries[0].ReasonText == "历史目录待审计", "legacy catalog reason stays explicitly restricted");

    WriteValidSnapshot(
        snapshotPath,
        includeUnexpectedMarketField: false,
        valuationState: "pending_validation",
        duplicateCanonicalId: false,
        canonicalId: "000905",
        monitoringState: "waiting",
        sourceState: "pending",
        reasonCode: "historical_data_retained_audit_pending");
    WriteManifestAndAnchor(snapshotPath, manifestPath, anchorPath, DateTimeOffset.UtcNow.AddHours(1));
    var retainedHistory = reader.Read(testRoot, anchorPath);
    Assert(retainedHistory.State == LocalCatalogSnapshotState.VerifiedRestrictedCatalog, "retained legacy history remains a restricted catalog projection");
    Assert(retainedHistory.Entries[0].ReasonText == "历史记录已保留，待审计", "retained history is not misrepresented as current monitoring or valuation data");

    WriteValidSnapshot(
        snapshotPath,
        includeUnexpectedMarketField: false,
        valuationState: "pending_validation",
        duplicateCanonicalId: false,
        canonicalId: "000300",
        monitoringState: "waiting",
        sourceState: "pending",
        reasonCode: "historical_pe_pb_retained_audit_pending");
    WriteManifestAndAnchor(snapshotPath, manifestPath, anchorPath, DateTimeOffset.UtcNow.AddHours(1));
    var retainedMetrics = reader.Read(testRoot, anchorPath);
    Assert(retainedMetrics.State == LocalCatalogSnapshotState.VerifiedRestrictedCatalog, "retained PE/PB coverage remains a restricted catalog projection");
    Assert(retainedMetrics.Entries[0].ReasonText == "PE/PB 历史基础指标已保留，待口径审计", "retained metrics do not open a valuation conclusion");

    var searchEntries = new[]
    {
        new LocalCatalogEntry("000300", "Test Index", "Broad", "Restricted", "Restricted", "Restricted", "Catalog only"),
        new LocalCatalogEntry("000905", "Second Index", "Theme", "Restricted", "Restricted", "Restricted", "Catalog only"),
    };
    Assert(VerifiedCatalogSearch.Suggest(searchEntries, "000300").Single() == "000300 · Test Index · Broad", "catalog search matches a verified canonical identifier");
    Assert(VerifiedCatalogSearch.Suggest(searchEntries, "broad").Single() == "000300 · Test Index · Broad", "catalog search matches a verified category");
    Assert(VerifiedCatalogSearch.Format(searchEntries[0]) == "000300 · Test Index · Broad", "catalog search suggestion exposes only identity and category");
    Assert(VerifiedCatalogSearch.Suggest(searchEntries, "   ").Count == 0, "blank catalog search returns no suggestions");
    Assert(VerifiedCatalogSearch.FilterByCategory(searchEntries, "Theme").Single().CanonicalId == "000905", "catalog filter only returns the selected verified category");
    Assert(VerifiedCatalogSearch.FilterByCategory(searchEntries, "").Count == 2, "empty catalog filter keeps all verified entries");
    Assert(VerifiedCatalogSearch.FilterByCategories(searchEntries, "Broad", "Broad").Single().CanonicalId == "000300", "two-level catalog filter intersects signed category and controlled research category");
    Assert(VerifiedCatalogSearch.FilterByCategories(searchEntries, "Broad", "Theme").Count == 0, "two-level catalog filter fails closed when category selectors do not intersect");
    var updatedCatalogEntry = searchEntries[0] with { MonitoringText = "已更新（监测）", MonitoringDateText = "2026-08-20" };
    var delayedCatalogEntry = searchEntries[0] with { MonitoringText = "更新延迟", MonitoringDateText = "2026-08-21" };
    Assert(MonitoringStatusPresentation.FormatDataDate(updatedCatalogEntry).StartsWith("监测数据日期：2026-08-20", StringComparison.Ordinal), "accepted monitoring state may show an accepted monitoring date");
    Assert(MonitoringStatusPresentation.FormatDataDate(delayedCatalogEntry).Contains("监测目标日期：2026-08-21", StringComparison.Ordinal) && !MonitoringStatusPresentation.FormatDataDate(delayedCatalogEntry).Contains("监测数据日期", StringComparison.Ordinal), "delayed state never relabels the target date as accepted monitoring data");
    Assert(MonitoringStatusPresentation.FormatDataDate(searchEntries[0]).Length == 0, "missing monitoring date stays unavailable instead of borrowing retained history");
    var staleStatusSnapshot = LocalMonitoringStatusSnapshotResult.Verified(
        new Dictionary<string, LocalMonitoringStatus>(StringComparer.Ordinal)
        {
            ["000300"] = new LocalMonitoringStatus("数据异常", "历史补采异常", "20260817", "20260814", 0),
        },
        "状态更新时间：2026-08-24 18:00");
    var newerMarketSnapshot = LocalMonitoringMarketSnapshotResult.Verified(
        new Dictionary<string, LocalMonitoringMarketPoint>(StringComparer.Ordinal)
        {
            ["000300"] = new LocalMonitoringMarketPoint("20260824", 1d, 1d, 0d),
        });
    Assert(MonitoringProjectionConsistency.HasNewerVerifiedMarketThanStatus(staleStatusSnapshot, newerMarketSnapshot, "000300"),
        "a newer verified market envelope is held when its status envelope is older");
    Assert(!MonitoringProjectionConsistency.HasNewerVerifiedMarketThanStatus(staleStatusSnapshot, newerMarketSnapshot, "000905"),
        "a timing mismatch cannot be inferred for a different identity");
    var sameDayUpdatedStatus = LocalMonitoringStatusSnapshotResult.Verified(
        new Dictionary<string, LocalMonitoringStatus>(StringComparer.Ordinal)
        {
            ["000300"] = new LocalMonitoringStatus("已更新（监测）", "当日更新", "20260824"),
        },
        "状态更新时间：2026-08-24 18:00");
    Assert(MonitoringProjectionConsistency.CanDisplayCurrentMarketPoint(sameDayUpdatedStatus, newerMarketSnapshot, "000300"),
        "only a same-day updated status may display its verified market point");
    var mismatchedUpdatedStatus = sameDayUpdatedStatus with
    {
        Entries = new Dictionary<string, LocalMonitoringStatus>(StringComparer.Ordinal)
        {
            ["000300"] = new LocalMonitoringStatus("已更新（监测）", "过期状态", "20260823"),
        },
    };
    Assert(!MonitoringProjectionConsistency.CanDisplayCurrentMarketPoint(mismatchedUpdatedStatus, newerMarketSnapshot, "000300"),
        "a verified market point cannot upgrade an older updated status");
    var invalidDateStatus = sameDayUpdatedStatus with
    {
        Entries = new Dictionary<string, LocalMonitoringStatus>(StringComparer.Ordinal)
        {
            ["000300"] = new LocalMonitoringStatus("已更新（监测）", "非法日期", "20260230"),
        },
    };
    Assert(!MonitoringProjectionConsistency.CanDisplayCurrentMarketPoint(invalidDateStatus, newerMarketSnapshot, "000300"),
        "an invalid trade date fails closed before any market point is displayed");
    var rollout = new LocalMonitoringRolloutStatus("当前日更范围：5 条；已完成审计阶段：1。", "下一阶段：MVP20（20 条）已准入，等待受控启动。正式估值始终关闭。");
    Assert(rollout.StatusText.Contains("5 条", StringComparison.Ordinal) && rollout.DetailText.Contains("MVP20", StringComparison.Ordinal), "signed rollout projection can describe the current audited scope without opening valuation");
    var failedFirstFiveGate = MonitoringRolloutGate.Resolve(rollout, LocalMonitoringAuditResult.Failed("20260820", 5, 5));
    Assert(failedFirstFiveGate.StatusText.Contains("首批五", StringComparison.Ordinal)
        && failedFirstFiveGate.DetailText.Contains("保持受限", StringComparison.Ordinal)
        && !failedFirstFiveGate.DetailText.Contains("已准入", StringComparison.Ordinal),
        "a failed signed first-five audit blocks MVP20 display even when an older rollout snapshot says ready");
    var failedAuditStatus = LocalMonitoringAuditResult.Failed("20260820", 5, 0).StatusText;
    Assert(failedAuditStatus.Contains("审计路由 5/5", StringComparison.Ordinal)
        && failedAuditStatus.Contains("回执 0/5", StringComparison.Ordinal)
        && failedAuditStatus.Contains("正式估值保持关闭", StringComparison.Ordinal),
        "a failed first-five audit exposes only safe route and receipt counts while keeping valuation closed");
    var failedAuditReason = LocalMonitoringAuditResult.Failed("20260820", 5, 0, "batch_not_clean_success").StatusText;
    Assert(failedAuditReason.Contains("批次未完整成功，存在未完成或失败路线", StringComparison.Ordinal)
        && !failedAuditReason.Contains("batch_not_clean_success", StringComparison.Ordinal),
        "a known audit failure is mapped to fixed Chinese text instead of reflecting a machine-facing code");
    var failedRunLinkage = LocalMonitoringAuditResult.Failed("20260820", 5, 0, "update_run_linkage_mismatch").StatusText;
    Assert(failedRunLinkage.Contains("批次运行账本与监测结果不一致", StringComparison.Ordinal)
        && !failedRunLinkage.Contains("update_run_linkage_mismatch", StringComparison.Ordinal),
        "a batch-to-run linkage failure is mapped to fixed Chinese text instead of reflecting a machine-facing code");
    var failedLicenseEvidence = LocalMonitoringAuditResult.Failed("20260820", 5, 0, "license_evidence_unverified").StatusText;
    Assert(failedLicenseEvidence.Contains("本机来源许可未通过核验", StringComparison.Ordinal)
        && !failedLicenseEvidence.Contains("license_evidence_unverified", StringComparison.Ordinal),
        "a license-evidence failure is mapped to fixed Chinese text instead of reflecting a machine-facing code");
    var failedRouteManifest = LocalMonitoringAuditResult.Failed("20260820", 5, 0, "first5_routes_invalid").StatusText;
    Assert(failedRouteManifest.Contains("首批五路线清单未通过完整性校验", StringComparison.Ordinal)
        && !failedRouteManifest.Contains("first5_routes_invalid", StringComparison.Ordinal),
        "a route-manifest failure is mapped to fixed Chinese text instead of reflecting a machine-facing code");

    var passedFirstFiveGate = MonitoringRolloutGate.Resolve(rollout, LocalMonitoringAuditResult.Passed("20260820", 5, 5));
    Assert(passedFirstFiveGate == rollout,
        "a passing signed first-five audit preserves the signed rollout projection without opening valuation");
    var metricSearchEntries = new[]
    {
        new LocalCatalogEntry("000922", "Dividend Index", "红利价值", "Restricted", "Restricted", "Restricted", "Catalog only"),
        new LocalCatalogEntry("H30318CSI", "Technology Index", "科技与传媒", "Restricted", "Restricted", "Restricted", "Catalog only"),
    };
    Assert(VerifiedCatalogSearch.Suggest(metricSearchEntries, "DY").Single().StartsWith("000922", StringComparison.Ordinal), "metric alias search maps DY to the controlled dividend model scope");
    Assert(VerifiedCatalogSearch.Suggest(metricSearchEntries, "PEG").Single().StartsWith("H30318CSI", StringComparison.Ordinal), "metric search returns only verified identities whose model scope includes PEG");
    var categorySummaries = VerifiedCatalogSearch.SummarizeCategories(searchEntries, new[] { "000300" });
    Assert(categorySummaries.Count == 2 && categorySummaries.Single(summary => summary.Category == "Broad") is { EntryCount: 1, HistoricalCoverageCount: 1 }, "verified category summary counts only signed retained-history identifiers");
    Assert(categorySummaries.Single(summary => summary.Category == "Theme") is { EntryCount: 1, HistoricalCoverageCount: 0 }, "category summary keeps uncovered identities visibly separate from coverage");
    var browseRow = new VerifiedCatalogBrowseRow(searchEntries[0], "Broad", "2020-01-01 至 2026-08-14 · 1,500 点");
    Assert(browseRow.DisplayName == "Test Index" && !browseRow.HistoricalCoverageText.Contains("待", StringComparison.Ordinal), "catalog browse row exposes retained-history coverage without market fields");
    Assert(browseRow.ToString() == browseRow.AccessibleName && !browseRow.ToString().Contains("VerifiedCatalogBrowseRow", StringComparison.Ordinal), "virtualized catalog item fallback exposes the bounded Narrator summary instead of record diagnostics");
    Assert(LocalResearchQuestionRouter.ResolveTopic("系统如何自动评估这条指数？") == LocalResearchQuestionRouter.AssessmentMethod, "local research question routes model-method wording to the controlled assessment explanation");
    Assert(LocalResearchQuestionRouter.ResolveTopic("为什么未开放正式估值和评分？") == LocalResearchQuestionRouter.ValuationGate, "local research question routes gated valuation wording to the formal-gate explanation");
    Assert(LocalResearchQuestionRouter.ResolveTopic("现在可以买入吗？") == LocalResearchQuestionRouter.Boundary, "decision-oriented local research question is restricted to the no-recommendation boundary");
    Assert(LocalResearchQuestionRouter.ResolveTopic("下一步需要核验哪些资料？") == LocalResearchQuestionRouter.NextSteps, "local research question routes evidence-completion wording to next steps");
    Assert(LocalResearchQuestionRouter.ResolveTopic("这只指数的数据还缺什么？产品和成分是否齐全？") == LocalResearchQuestionRouter.DataCompleteness, "local research question routes evidence-gap wording to the per-index data-completeness explanation");
    Assert(LocalResearchQuestionRouter.ResolveTopic("自选指数如何比较？") == LocalResearchQuestionRouter.WatchlistComparison, "local research question routes watchlist wording to the bounded comparison");
    Assert(LocalResearchQuestionRouter.ResolveTopic("随意输入") == LocalResearchQuestionRouter.Facts, "unknown local research wording falls back to verified facts only");
    var unavailableResearchMatrix = ResearchEvidenceRequirementMatrixPlanner.Create("000300", LocalResearchEvidenceSnapshot.Unavailable());
    Assert(unavailableResearchMatrix.Rows.Count == 3
        && unavailableResearchMatrix.Rows.Single(row => row.Requirement == "候选资料").StatusText == "尚未收集"
        && unavailableResearchMatrix.Rows.Where(row => row.Requirement != "候选资料").All(row => row.StatusText == "摘要未校验")
        && unavailableResearchMatrix.SummaryText.Contains("正式估值", StringComparison.Ordinal),
        "unavailable candidate material and unverified reviewed-evidence envelope remain separately restricted");
    var verifiedResearchSnapshot = LocalResearchEvidenceSnapshot.Verified(
        new Dictionary<string, LocalProductMappingCoverage>(StringComparer.Ordinal)
        {
            ["000300"] = new LocalProductMappingCoverage("000300", "20260820", 2, 1),
        },
        new Dictionary<string, LocalConstituentCoverage>(StringComparer.Ordinal)
        {
            ["000300"] = new LocalConstituentCoverage("000300", "20260820", 300, 18),
        },
        []);
    var verifiedResearchMatrix = ResearchEvidenceRequirementMatrixPlanner.Create("000300", verifiedResearchSnapshot);
    Assert(verifiedResearchMatrix.Rows.Count == 3
        && verifiedResearchMatrix.Rows.Where(row => row.Requirement != "候选资料").All(row => row.StatusText == "摘要已核验")
        && verifiedResearchMatrix.Rows.Where(row => row.Requirement != "候选资料").All(row => !row.DetailText.Contains("推荐", StringComparison.Ordinal) || row.DetailText.Contains("不据此", StringComparison.Ordinal)),
        "verified count-only research evidence is visible without turning into a product recommendation");
    Assert(ResearchEvidenceRequirementMatrixPlanner.Create("930903", verifiedResearchSnapshot).Rows.Count == 0,
        "permanently prohibited identity never receives a product or constituent evidence route");
    Assert(ResearchEvidenceRequirementMatrixPlanner.Create("930903CSI", verifiedResearchSnapshot).Rows.Count == 0,
        "catalogue-form permanently prohibited identity never receives a product or constituent evidence route");
    var partialCandidateMatrix = ResearchEvidenceRequirementMatrixPlanner.Create(
        "000300",
        LocalResearchEvidenceSnapshot.Unavailable(),
        LocalCandidateCollectionStatus.PartialRestricted(1, "20260824", "ETF 基础资料接口当前受限"));
    Assert(partialCandidateMatrix.Rows.Count == 3
        && partialCandidateMatrix.Rows.Single(row => row.Requirement == "候选资料").StatusText == "候选受限"
        && partialCandidateMatrix.Rows.All(row => row.StatusText != "摘要已核验"),
        "a partial first-five candidate cache remains visibly restricted and cannot become reviewed evidence");
    var completeCandidateMatrix = ResearchEvidenceRequirementMatrixPlanner.Create(
        "000905",
        LocalResearchEvidenceSnapshot.Unavailable(),
        LocalCandidateCollectionStatus.CompleteCandidateSet(9, "20260824"));
    Assert(completeCandidateMatrix.Rows.Single(row => row.Requirement == "候选资料").StatusText == "待人工审核"
        && completeCandidateMatrix.SummaryText.Contains("正式估值保持关闭", StringComparison.Ordinal),
        "a complete candidate set remains pending review and never opens formal valuation");
    Assert(ResearchEvidenceRequirementMatrixPlanner.Create("000852", LocalResearchEvidenceSnapshot.Unavailable(), LocalCandidateCollectionStatus.CompleteCandidateSet(9, "20260824"))
            .Rows.Single(row => row.Requirement == "候选资料").StatusText == "不适用",
        "candidate collection scope is not inferred from a first-five cache to another catalog identity");
    Assert(LocalResearchEvidenceImportGateway.TryCreateCommand("reviewed-evidence.json", apply: false, out var evidencePreflight)
        && !evidencePreflight.Apply
        && evidencePreflight.EvidencePath.EndsWith("\\reviewed-evidence.json", StringComparison.Ordinal),
        "desktop evidence intake accepts only a simple JSON filename within its controlled inbox");
    Assert(!LocalResearchEvidenceImportGateway.TryCreateCommand("..\\outside.json", apply: false, out _)
        && !LocalResearchEvidenceImportGateway.TryCreateCommand("C:\\outside.json", apply: true, out _),
        "desktop evidence intake rejects path traversal and absolute paths before starting a local process");
    var readyEvidenceResult = LocalResearchEvidenceImportGateway.ParseResult("{\"status\":\"ready\",\"monitoring_only\":true,\"formal_valuation\":\"disabled\",\"productCount\":2,\"constituentCount\":300}", apply: false);
    Assert(readyEvidenceResult is { IsAccepted: true, ProductCount: 2, ConstituentCount: 300, SnapshotPublished: true },
        "desktop evidence intake accepts only a monitoring-only preflight response with formal valuation disabled");
    Assert(!LocalResearchEvidenceImportGateway.ParseResult("{\"status\":\"ready\",\"monitoring_only\":false,\"formal_valuation\":\"disabled\",\"productCount\":2,\"constituentCount\":300}", apply: false).IsAccepted,
        "desktop evidence intake rejects a response that attempts to loosen the monitoring-only boundary");
    Assert(LocalResearchEvidenceImportGateway.IsAcceptedSnapshotRefreshResult("{\"status\":\"written\",\"monitoring_only\":true,\"formal_valuation\":\"disabled\",\"desktopResearchEvidenceSnapshot\":\"written\"}"),
        "desktop accepts only a local-only written evidence-projection recovery contract");
    Assert(!LocalResearchEvidenceImportGateway.IsAcceptedSnapshotRefreshResult("{\"status\":\"written\",\"monitoring_only\":true,\"formal_valuation\":\"enabled\",\"desktopResearchEvidenceSnapshot\":\"written\"}"),
        "desktop rejects a projection recovery contract that attempts to enable formal valuation");
    var watchlistDirectory = Path.Combine(testRoot, "watchlist");
    var watchlistAllowedIds = new HashSet<string>(StringComparer.Ordinal) { "000300", "000922" };
    var watchlist = new LocalWatchlistService(watchlistDirectory);
    Assert(watchlist.Read(watchlistAllowedIds).Count == 0, "a new local watchlist starts empty");
    Assert(!watchlist.SetMembership("930903", true, watchlistAllowedIds), "permanently prohibited identity cannot enter the local watchlist");
    Assert(watchlist.SetMembership("000300", true, watchlistAllowedIds), "a verified identity can be added to the local watchlist");
    Assert(new LocalWatchlistService(watchlistDirectory).Read(watchlistAllowedIds).SetEquals(new[] { "000300" }), "local watchlist membership survives a service restart");
    File.WriteAllText(Path.Combine(watchlistDirectory, "watchlist.v1.json"), "{\"schema\":\"guanlan.local-watchlist.v1\",\"ids\":[\"000300\",\"930903\"]}");
    Assert(watchlist.Read(watchlistAllowedIds).Count == 0, "a malformed local watchlist fails closed instead of retaining a prohibited identity");
    Assert(watchlist.SetMembership("000922", true, watchlistAllowedIds), "a verified identity can recover a fail-closed local watchlist");
    Assert(new LocalWatchlistService(watchlistDirectory).Read(watchlistAllowedIds).SetEquals(new[] { "000922" }), "watchlist recovery keeps only the selected verified identity");
    Assert(VerifiedCatalogResearchTaxonomy.ResolveCategory(new LocalCatalogEntry("000951CSI", "300银行", "行业指数", "Restricted", "Restricted", "Restricted", "Catalog only")) == "金融行业", "generic industry banking identity maps to the controlled financial research category");
    Assert(VerifiedCatalogResearchTaxonomy.ResolveCategory(new LocalCatalogEntry("000933CSI", "中证医药", "行业指数", "Restricted", "Restricted", "Restricted", "Catalog only")) == "医药行业", "generic industry healthcare identity maps to the controlled healthcare research category");
    Assert(VerifiedCatalogResearchTaxonomy.ResolveCategory(new LocalCatalogEntry("399971", "中证传媒", "行业指数", "Restricted", "Restricted", "Restricted", "Catalog only")) == "科技与传媒", "generic industry media identity maps to the controlled technology and media research category");
    Assert(VerifiedCatalogResearchTaxonomy.ResolveCategory(new LocalCatalogEntry("H30023CSI", "800资本", "行业指数", "Restricted", "Restricted", "Restricted", "Catalog only")) == "金融行业", "ambiguous capital identity uses its exact financial model route");
    Assert(VerifiedCatalogResearchTaxonomy.ResolveCategory(new LocalCatalogEntry("H11050CSI", "AMAC综合", "行业指数", "Restricted", "Restricted", "Restricted", "Catalog only")) == "综合企业", "ambiguous diversified identity uses its exact composite-enterprise route");
    Assert(VerifiedCatalogResearchTaxonomy.ResolveCategory(new LocalCatalogEntry("H30251CSI", "500原料", "行业指数", "Restricted", "Restricted", "Restricted", "Catalog only")) == "周期与制造", "ambiguous materials identity uses its exact cyclical model route");
    Assert(VerifiedCatalogResearchTaxonomy.ResolveCategory(new LocalCatalogEntry("930696CSI", "500饮料", "成长与主题", "Restricted", "Restricted", "Restricted", "Catalog only")) == "消费行业", "broad signed growth category cannot route a beverage index away from its exact consumer model");
    Assert(VerifiedCatalogResearchTaxonomy.ResolveCategory(new LocalCatalogEntry("931079CSI", "5G通信", "成长与主题", "Restricted", "Restricted", "Restricted", "Catalog only")) == "科技与传媒", "broad signed growth category cannot route 5G communications away from its exact technology model");
    Assert(VerifiedCatalogResearchTaxonomy.ResolveCategory(new LocalCatalogEntry("H30015CSI", "800汽车", "成长与主题", "Restricted", "Restricted", "Restricted", "Catalog only")) == "周期与制造", "broad signed growth category cannot route autos away from its exact cyclical manufacturing model");
    Assert(VerifiedCatalogResearchTaxonomy.ResolveCategory(new LocalCatalogEntry("H30035CSI", "300非银", "成长与主题", "Restricted", "Restricted", "Restricted", "Catalog only")) == "金融行业", "broad signed growth category cannot route non-bank finance away from its exact financial model");
    Assert(VerifiedCatalogResearchTaxonomy.ResolveCategory(new LocalCatalogEntry("H30256CSI", "500金融地产", "成长与主题", "Restricted", "Restricted", "Restricted", "Catalog only")) == "金融行业", "broad signed growth category cannot route financial real estate away from its exact financial model");
    Assert(VerifiedCatalogResearchTaxonomy.ResolveCategory(new LocalCatalogEntry("unknown", "未匹配行业", "行业指数", "Restricted", "Restricted", "Restricted", "Catalog only")) == "行业指数", "unmatched industry identity remains in the signed generic category");
    Assert(IndexResearchProfileCatalog.For("000300").ModelName == "宽基模型", "CSI 300 uses the controlled broad-market model profile");
    Assert(!IndexResearchProfileCatalog.For("000922").FormalValuationEnabled, "CSI Dividend model profile keeps formal valuation disabled");
    Assert(IndexResearchProfileCatalog.For("000908CSI", "行业指数").ModelName == "行业模型", "industry catalog entries receive a conservative industry model family");
    Assert(IndexResearchProfileCatalog.For("H30079CSI", "成长与主题").ModelName == "成长/主题模型", "growth and theme catalog entries receive the growth model family");
    Assert(IndexResearchProfileCatalog.For("000803CSI", "价值与策略").ModelName == "策略/因子模型", "strategy catalog entries receive the factor model family");
    Assert(IndexResearchProfileCatalog.For("000901CSI", "金融行业").ModelName == "金融模型", "financial catalog entries receive the financial model family");
    Assert(IndexResearchProfileCatalog.For("H11050CSI", "综合企业").ModelName == "综合企业模型", "diversified enterprise identity receives its dedicated model family");
    Assert(IndexResearchProfileCatalog.For("000932CSI", "医药行业").MetricScope.Contains("PS", StringComparison.Ordinal), "healthcare profile preserves its distinct PS-capable metric scope");
    Assert(IndexResearchProfileCatalog.For("H30318CSI", "科技与传媒").ModelName == "科技/传媒模型", "technology catalog entries receive the technology model family");
    Assert(IndexResearchProfileCatalog.For("000999CSI", "商品").MetricScope.Contains("供需", StringComparison.Ordinal), "commodity catalog entries receive a non-equity model scope");
    Assert(IndexResearchProfileCatalog.For("H11001CSI", "债券与现金").MetricScope.Contains("久期", StringComparison.Ordinal), "fixed-income catalog entries receive a fixed-income model scope");
    Assert(!IndexResearchProfileCatalog.For("000908CSI", "行业指数").FormalValuationEnabled, "category model mapping never opens formal valuation");
    Assert(!IndexResearchProfileCatalog.For("000999CSI", "商品").FormalValuationEnabled, "non-equity model mapping never opens formal valuation");
    Assert(!IndexResearchProfileCatalog.For("unknown").FormalValuationEnabled, "unknown identity cannot open a formal valuation profile");

    var planningMetricEntries = new Dictionary<string, LocalMetricCoverage>(StringComparer.Ordinal)
    {
        ["000951CSI"] = new("000951CSI", "20200101", "20260814", ["PB", "ROE", "DY", "资本充足率"], 2000, HasVerifiedDefinitionEvidence: true),
        ["000932CSI"] = new("000932CSI", "20200101", "20260814", ["PE", "PB", "PS"], 2000, HasVerifiedDefinitionEvidence: true),
    };
    var planningMetrics = LocalMetricCoverageSnapshot.Verified(planningMetricEntries);
    var fieldNamesOnlyMetrics = LocalMetricCoverageSnapshot.Verified(new Dictionary<string, LocalMetricCoverage>(StringComparer.Ordinal)
    {
        ["000951CSI"] = new("000951CSI", "20200101", "20260814", ["PB", "ROE", "DY", "资本充足率"], 2000),
    });
    var planningHistory = LocalHistoricalCoverageSnapshot.Verified(new Dictionary<string, LocalHistoricalCoverage>(StringComparer.Ordinal)
    {
        ["000951CSI"] = new("000951CSI", "20200101", "20260814", 2000),
        ["000932CSI"] = new("000932CSI", "20200101", "20260814", 2000),
    });
    var financialEntry = new LocalCatalogEntry("000951CSI", "银行指数", "行业指数", "Restricted", "Restricted", "Restricted", "Catalog only");
    var financialPlan = AutomaticAssessmentPlanner.Create(financialEntry, IndexResearchProfileCatalog.For(financialEntry.CanonicalId, "金融行业"), "金融行业", planningMetrics, planningHistory);
    var monitoringPendingWorklist = DataCompletionPlanner.Create(financialEntry, "金融行业", financialPlan, productVerified: true, constituentVerified: true, historicalPointCount: 2000);
    Assert(monitoringPendingWorklist.NextActionText == "先完成受控收盘后监测与回执校验" && monitoringPendingWorklist.WorkPriority == 0,
        "a retained history or metric envelope never skips the current monitoring and receipt gate");
    Assert(monitoringPendingWorklist.ResearchCategory == "金融行业"
        && monitoringPendingWorklist.AccessibleName.Contains("研究分类：金融行业", StringComparison.Ordinal),
        "the completion worklist exposes only the controlled research category for a per-index route");
    var updatedFinancialEntry = financialEntry with { MonitoringText = "已更新（监测）" };
    var updatedMonitoringWorklist = DataCompletionPlanner.Create(updatedFinancialEntry, "金融行业", financialPlan, productVerified: true, constituentVerified: true, historicalPointCount: 2000);
    Assert(updatedMonitoringWorklist.NextActionText == "仍需来源、PIT 与独立验收；正式估值关闭" && updatedMonitoringWorklist.WorkPriority == 5,
        "a verified monitoring update advances the worklist without opening formal valuation");
    var failedFirstFiveWorklist = DataCompletionPlanner.Create(
        updatedFinancialEntry with { CanonicalId = "000300", DisplayName = "沪深300" },
        "宽基指数",
        financialPlan,
        productVerified: true,
        constituentVerified: true,
        historicalPointCount: 2000,
        firstFiveAudit: LocalMonitoringAuditResult.Failed("20260820", 5, 0, "batch_not_clean_success"));
    Assert(failedFirstFiveWorklist is
        {
            FirstFiveAuditText: "首批五审计：未通过（5/5 路由、0/5 回执）",
            NextActionText: "先完成首批五同批监测回执与审计；MVP20 不得提前启动",
            WorkPriority: 0,
        },
        "a failed same-day first-five audit keeps every representative route visibly blocked even when one monitoring row was updated");
    var stalePassedFirstFiveWorklist = DataCompletionPlanner.Create(
        updatedFinancialEntry with { CanonicalId = "000300", DisplayName = "沪深300" },
        "宽基指数",
        financialPlan,
        productVerified: true,
        constituentVerified: true,
        historicalPointCount: 2000,
        firstFiveAudit: LocalMonitoringAuditResult.Passed("20260821", 5, 5),
        latestMonitoringTradeDate: "20260828");
    Assert(stalePassedFirstFiveWorklist is
        {
            FirstFiveAuditText: "首批五审计：最近固定审计早于当前受信监测日期，按待审计处理",
            NextActionText: "先完成首批五同批监测回执与审计；MVP20 不得提前启动",
            WorkPriority: 0,
        },
        "a stale passing first-five audit remains blocked in the data-completion worklist");

    var sameDatePassedFirstFiveWorklist = DataCompletionPlanner.Create(
        updatedFinancialEntry with { CanonicalId = "000300", DisplayName = "沪深300" },
        "宽基指数",
        financialPlan,
        productVerified: true,
        constituentVerified: true,
        historicalPointCount: 2000,
        firstFiveAudit: LocalMonitoringAuditResult.Passed("20260828", 5, 5),
        latestMonitoringTradeDate: "20260828");
    Assert(sameDatePassedFirstFiveWorklist.FirstFiveAuditText == "首批五审计：已通过（仅监测层）"
        && sameDatePassedFirstFiveWorklist.NextActionText != "先完成首批五同批监测回执与审计；MVP20 不得提前启动",
        "a same-day first-five pass preserves the data-completion audit state without opening formal valuation");

    var filteredFirstFive = DataCompletionPlanner.Filter(
        new[] { updatedMonitoringWorklist, failedFirstFiveWorklist, stalePassedFirstFiveWorklist, sameDatePassedFirstFiveWorklist },
        "first-five-gate");
    Assert(filteredFirstFive.Count == 2
        && filteredFirstFive.Contains(failedFirstFiveWorklist)
        && filteredFirstFive.Contains(stalePassedFirstFiveWorklist)
        && !filteredFirstFive.Contains(sameDatePassedFirstFiveWorklist)
        && DataCompletionPlanner.Filter(filteredFirstFive, "not-a-real-scope").Count == 0,
        "data-completion filtering exposes every pending same-date audit state and fails closed for an unknown UI scope");
    var modelCoverageSummary = DataCompletionPlanner.BuildModelCoverageSummary(new[] { updatedMonitoringWorklist, failedFirstFiveWorklist });
    Assert(modelCoverageSummary.Contains("自动模型：已登记 2 条 / 1 类", StringComparison.Ordinal)
        && modelCoverageSummary.Contains("正式估值仍逐指数关闭", StringComparison.Ordinal)
        && failedFirstFiveWorklist.AccessibleName.Contains("自动模型：金融行业模型", StringComparison.Ordinal),
        "the data-completion worklist exposes the controlled model family while keeping its coverage summary value-free and formal-disabled");
    var monitoringSummary = DataCompletionPlanner.BuildMonitoringSummary(new[]
    {
        monitoringPendingWorklist,
        updatedMonitoringWorklist,
        DataCompletionPlanner.Create(financialEntry with { MonitoringText = "更新延迟" }, "金融行业", financialPlan, productVerified: false, constituentVerified: false, historicalPointCount: 0),
        DataCompletionPlanner.Create(financialEntry with { MonitoringText = "数据异常" }, "金融行业", financialPlan, productVerified: false, constituentVerified: false, historicalPointCount: 0),
    });
    Assert(monitoringSummary == "当日监测：已更新 1；更新延迟 1；数据异常 1；受限 1",
        "the data-completion summary uses a fixed monitoring vocabulary and counts restricted rows without reflecting arbitrary text");
    Assert(financialPlan.ModelFamily == "金融行业模型" && financialPlan.RequiredMetrics.Contains("PB") && financialPlan.RequiredMetrics.Contains("ROE") && financialPlan.RequiredMetrics.Contains("DY") && !financialPlan.RequiredMetrics.Contains("PE"), "financial identity uses PB/ROE/DY evidence rather than a broad-market PE model");
    Assert(financialPlan.RoutingBasis == "已核验名称分类", "generic industry entries only use the reviewed display-name taxonomy after exact and catalogue-category routes");
    Assert(financialPlan.AssessmentState == "正式门禁待关闭" && financialPlan.BlockingGates.Contains("正式估值门禁未关闭"), "financial plan exposes the formal gate instead of manufacturing a score");
    Assert(financialPlan.IsModelRegistered && financialPlan.HasRequiredMetricCoverage && financialPlan.HasRequiredHistoricalCoverage && !financialPlan.IsFormalEvaluationEligible, "model, metric, history, and formal-evaluation gates remain distinct");
    var staleHistory = LocalHistoricalCoverageSnapshot.Verified(
        new Dictionary<string, LocalHistoricalCoverage>(StringComparer.Ordinal)
        {
            ["000951CSI"] = new("000951CSI", "20200101", "20180202", 2000),
        },
        new DateOnly(2026, 8, 21));
    var staleHistoryPlan = AutomaticAssessmentPlanner.Create(
        financialEntry,
        IndexResearchProfileCatalog.For(financialEntry.CanonicalId, "金融行业"),
        "金融行业",
        planningMetrics,
        staleHistory);
    Assert(!staleHistoryPlan.HasRequiredHistoricalCoverage
        && staleHistoryPlan.AssessmentState == "历史数据陈旧"
        && staleHistoryPlan.BlockingGates.Any(gate => gate.StartsWith("历史覆盖已过期", StringComparison.Ordinal)),
        "a long but stale retained history series cannot satisfy a model history gate");
    var staleHistoryWorklist = DataCompletionPlanner.Create(updatedFinancialEntry, "金融行业", staleHistoryPlan, productVerified: true, constituentVerified: true, historicalPointCount: 2000);
    Assert(staleHistoryWorklist is { HistoryGateText: "基础历史：已过期，待刷新", NextActionText: "刷新同口径基础历史，并复核来源与日期" },
        "stale history is explicitly routed to refresh rather than being presented as complete");
    var fieldNamesOnlyPlan = AutomaticAssessmentPlanner.Create(financialEntry, IndexResearchProfileCatalog.For(financialEntry.CanonicalId, "金融行业"), "金融行业", fieldNamesOnlyMetrics, planningHistory);
    Assert(!fieldNamesOnlyPlan.HasRequiredMetricCoverage
        && fieldNamesOnlyPlan.AssessmentState == "字段口径未验证"
        && fieldNamesOnlyPlan.BlockingGates.Contains("基础字段定义、单位、PR/TR 与来源回执未通过校验"),
        "field names alone never enable an index-specific automatic assessment model");
    var partialDataWorklist = DataCompletionPlanner.Create(updatedFinancialEntry, "金融行业", financialPlan, productVerified: true, constituentVerified: false, historicalPointCount: 2000);
    Assert(partialDataWorklist is { MetricGateText: "模型字段：定义已核验（PB、ROE、股息率 TTM、资本充足率）；基础指标监测：待单独准入", HistoryGateText: "基础历史：已达 2,000 点", ResearchEvidenceText: "产品已核验；成分待证据" }
        && partialDataWorklist.NextActionText == "补齐代表产品与成分透视证据",
        "data completion worklist reports a partial product/constituent evidence gap without opening valuation");
    var missingMetricWorklist = DataCompletionPlanner.Create(updatedFinancialEntry, "金融行业", fieldNamesOnlyPlan, productVerified: false, constituentVerified: false, historicalPointCount: 2000);
    Assert(missingMetricWorklist is { MetricGateText: "模型字段：已保留，待口径审计（PB、ROE、股息率 TTM、资本充足率）；基础指标监测：待单独准入" }
        && missingMetricWorklist.NextActionText == "核验已保留字段的来源、单位与 PR/TR 口径"
        && !missingMetricWorklist.AccessibleName.Contains("正式估值：已开放", StringComparison.Ordinal),
        "data completion worklist prioritizes model-specific field definitions before later evidence");
    var csi300MonitoringPlan = AutomaticAssessmentPlanner.Create(
        updatedFinancialEntry with { CanonicalId = "000300", DisplayName = "沪深300", Category = "宽基指数" },
        IndexResearchProfileCatalog.For("000300", "宽基指数"),
        "宽基指数",
        planningMetrics,
        planningHistory);
    var csi300MonitoringWorklist = DataCompletionPlanner.Create(
        updatedFinancialEntry with { CanonicalId = "000300", DisplayName = "沪深300", Category = "宽基指数" },
        "宽基指数",
        csi300MonitoringPlan,
        productVerified: false,
        constituentVerified: false,
        historicalPointCount: 0,
        admittedMetricCanonicalIds: new HashSet<string>(StringComparer.Ordinal) { "000300", "000905" });
    Assert(csi300MonitoringWorklist.MetricGateText.Contains("基础指标监测：已准入（PE、PE_TTM、PB；仍待当日回执）", StringComparison.Ordinal)
        && csi300MonitoringWorklist.NextActionText.StartsWith("先完成首批五同批监测回执与审计", StringComparison.Ordinal)
        && !csi300MonitoringWorklist.AccessibleName.Contains("正式估值：已开放", StringComparison.Ordinal),
        "only the two hash-pinned broad routes expose their limited monitoring admission while the first-five audit and valuation gates retain priority");
    var unverifiedMetricAdmissionWorklist = DataCompletionPlanner.Create(
        updatedFinancialEntry with { CanonicalId = "000300", DisplayName = "沪深300", Category = "宽基指数" },
        "宽基指数",
        csi300MonitoringPlan,
        productVerified: false,
        constituentVerified: false,
        historicalPointCount: 0,
        admittedMetricCanonicalIds: null);
    Assert(unverifiedMetricAdmissionWorklist.MetricGateText.Contains("基础指标监测：待单独准入", StringComparison.Ordinal),
        "an unavailable or tampered field-admission contract cannot open even limited monitoring in the worklist");
    var prohibitedWorklist = DataCompletionPlanner.Create(
        new LocalCatalogEntry("930903.CSI", "禁配身份", "红利", "受限", "受限", "受限", "身份禁配"),
        "金融行业",
        financialPlan,
        productVerified: true,
        constituentVerified: true,
        historicalPointCount: 0,
        admittedMetricCanonicalIds: new HashSet<string>(StringComparer.Ordinal) { "930903" });
    Assert(prohibitedWorklist.NextActionText == "身份禁配：不纳入监测、估值或补齐队列" && prohibitedWorklist.WorkPriority == 99
        && prohibitedWorklist.MetricGateText.Contains("基础指标监测：待单独准入", StringComparison.Ordinal)
        && !prohibitedWorklist.AccessibleName.Contains("投资结论", StringComparison.Ordinal),
        "prohibited 930903 remains outside monitoring admission, data completion and valuation even if a caller supplies it");
    Assert(financialPlan.ModelVersion == $"{AssessmentModelRegistry.ModelVersion}+{AutomaticAssessmentEngine.PositionSemanticsVersion}",
        "a registered assessment plan carries the traceable registry and position-semantics versions");
    Assert(financialPlan.EvaluationComponents.Where(component => component.Role == "valuation").Select(component => component.Metric).OrderBy(metric => metric).SequenceEqual(new[] { "DY", "PB" }),
        "financial valuation position uses PB and dividend yield while ROE and capital adequacy remain mandatory context gates");
    var closedFinancialResult = AutomaticAssessmentEngine.TryCalculate(financialPlan, Array.Empty<AssessmentEvidence>());
    Assert(!closedFinancialResult.IsCalculated && closedFinancialResult.PositionScore is null && closedFinancialResult.RestrictedReason == "正式估值门禁未关闭",
        "the calculation engine cannot bypass the per-index formal valuation gate");
    var syntheticFormalFinancialPlan = financialPlan with { IsFormalEvaluationEligible = true };
    var syntheticFinancialResult = AutomaticAssessmentEngine.TryCalculate(syntheticFormalFinancialPlan, new[]
    {
        new AssessmentEvidence("PB", 70d, true),
        new AssessmentEvidence("ROE", null, true),
        new AssessmentEvidence("DY", 60d, true),
        new AssessmentEvidence("资本充足率", null, true),
    });
    Assert(syntheticFinancialResult is { IsCalculated: true, PositionScore: 58d },
        "financial blueprint applies its own PB/DY weights and directions only after every context gate passes");
    Assert(syntheticFinancialResult.PositionSemanticsVersion == AutomaticAssessmentEngine.PositionSemanticsVersion,
        "a calculated valuation position records its direction-semantics version");
    Assert(syntheticFinancialResult.AssessmentRouteId == financialPlan.AssessmentRouteId
        && syntheticFinancialResult.ModelVersion == financialPlan.ModelVersion
        && closedFinancialResult.AssessmentRouteId == financialPlan.AssessmentRouteId
        && closedFinancialResult.ModelVersion == financialPlan.ModelVersion,
        "both calculated and restricted assessment results retain their exact route and model-version traceability");
    var lowValuationFinancialResult = AutomaticAssessmentEngine.TryCalculate(syntheticFormalFinancialPlan, new[]
    {
        new AssessmentEvidence("PB", 10d, true),
        new AssessmentEvidence("ROE", null, true),
        new AssessmentEvidence("DY", 90d, true),
        new AssessmentEvidence("资本充足率", null, true),
    });
    var highValuationFinancialResult = AutomaticAssessmentEngine.TryCalculate(syntheticFormalFinancialPlan, new[]
    {
        new AssessmentEvidence("PB", 90d, true),
        new AssessmentEvidence("ROE", null, true),
        new AssessmentEvidence("DY", 10d, true),
        new AssessmentEvidence("资本充足率", null, true),
    });
    Assert(lowValuationFinancialResult is { IsCalculated: true, PositionScore: 10d }
        && highValuationFinancialResult is { IsCalculated: true, PositionScore: 90d },
        "valuation-position direction remains 0 for historically lower and 100 for historically higher financial valuation");

    // The first representative cohort is deliberately more specific than the
    // broad category families. These plans prove that individual identities do
    // not silently share a generic formula when their research constraints
    // differ (small-cap cycle, low-vol factor validity, or media profitability).
    var firstFiveMetrics = LocalMetricCoverageSnapshot.Verified(new Dictionary<string, LocalMetricCoverage>(StringComparer.Ordinal)
    {
        ["000300"] = new("000300", "20200101", "20260814", ["PE", "PB", "盈利收益率", "ROE"], 2000, HasVerifiedDefinitionEvidence: true),
        ["000905"] = new("000905", "20200101", "20260814", ["PE", "PB", "盈利收益率", "ROE", "盈利周期"], 2000, HasVerifiedDefinitionEvidence: true),
        ["000922"] = new("000922", "20200101", "20260814", ["DY", "PE", "分红持续性", "现金流"], 2000, HasVerifiedDefinitionEvidence: true),
        ["H30269"] = new("H30269", "20200101", "20260814", ["DY", "PE", "分红持续性", "低波因子有效性"], 2000, HasVerifiedDefinitionEvidence: true),
        ["399971"] = new("399971", "20200101", "20260814", ["PS", "营收增长", "盈利覆盖", "景气周期"], 2000, HasVerifiedDefinitionEvidence: true),
    });
    var firstFiveHistory = LocalHistoricalCoverageSnapshot.Verified(new Dictionary<string, LocalHistoricalCoverage>(StringComparer.Ordinal)
    {
        ["000300"] = new("000300", "20200101", "20260814", 2000),
        ["000905"] = new("000905", "20200101", "20260814", 2000),
        ["000922"] = new("000922", "20200101", "20260814", 2000),
        ["H30269"] = new("H30269", "20200101", "20260814", 2000),
        ["399971"] = new("399971", "20200101", "20260814", 2000),
    });
    var firstFivePlans = new[]
    {
        AutomaticAssessmentPlanner.Create(new LocalCatalogEntry("000300", "沪深300", "宽基指数", "Restricted", "Restricted", "Restricted", "Catalog only"), IndexResearchProfileCatalog.For("000300", "宽基指数"), "宽基指数", firstFiveMetrics, firstFiveHistory),
        AutomaticAssessmentPlanner.Create(new LocalCatalogEntry("000905", "中证500", "宽基指数", "Restricted", "Restricted", "Restricted", "Catalog only"), IndexResearchProfileCatalog.For("000905", "宽基指数"), "宽基指数", firstFiveMetrics, firstFiveHistory),
        AutomaticAssessmentPlanner.Create(new LocalCatalogEntry("000922", "中证红利", "红利价值", "Restricted", "Restricted", "Restricted", "Catalog only"), IndexResearchProfileCatalog.For("000922", "红利价值"), "红利价值", firstFiveMetrics, firstFiveHistory),
        AutomaticAssessmentPlanner.Create(new LocalCatalogEntry("H30269", "红利低波", "红利价值", "Restricted", "Restricted", "Restricted", "Catalog only"), IndexResearchProfileCatalog.For("H30269", "红利价值"), "红利价值", firstFiveMetrics, firstFiveHistory),
        AutomaticAssessmentPlanner.Create(new LocalCatalogEntry("399971", "中证传媒", "行业指数", "Restricted", "Restricted", "Restricted", "Catalog only"), IndexResearchProfileCatalog.For("399971", "科技与传媒"), "科技与传媒", firstFiveMetrics, firstFiveHistory),
    };
    Assert(firstFivePlans.All(plan => plan.RoutingBasis == "精确指数配置")
        && firstFivePlans.Select(plan => plan.ModelFamily).Distinct(StringComparer.Ordinal).Count() == 5
        && firstFivePlans.Select(plan => plan.AssessmentRouteId).Distinct(StringComparer.Ordinal).Count() == 5,
        "each first-five representative identity keeps an exact, separately traceable assessment plan");
    Assert(firstFivePlans.Single(plan => plan.ModelFamily == "宽基模型 · 中证500方案").RequiredMetrics.Contains("盈利周期")
        && firstFivePlans.Single(plan => plan.ModelFamily == "红利低波模型 · 独立方案").RequiredMetrics.Contains("低波因子有效性"),
        "CSI 500 and dividend-low-vol retain their own cycle and factor gates rather than sharing CSI 300 or CSI Dividend requirements");
    var mediaPlan = firstFivePlans.Single(plan => plan.ModelFamily == "传媒成长模型 · 中证传媒方案");
    Assert(mediaPlan.RequiredMetrics.Contains("PS") && !mediaPlan.RequiredMetrics.Contains("PE") && !mediaPlan.RequiredMetrics.Contains("PEG"),
        "CSI Media uses its PS and profitability-coverage route and never forces PE or PEG into its automatic assessment");
    Assert(firstFivePlans.All(plan => !plan.IsFormalEvaluationEligible),
        "exact index plans remain formal-disabled until their independent evidence gates close");
    Assert(firstFivePlans.All(plan => !plan.HasRequiredMetricCoverage),
        "field names alone never satisfy an exact representative-index definition policy");
    var csiDividendEntry = new LocalCatalogEntry("000922", "中证红利", "红利价值", "Restricted", "Restricted", "Restricted", "Catalog only");
    var wrongDividendDefinitions = new LocalMetricCoverage("000922", "20200101", "20260814", ["DY", "PE", "分红持续性", "现金流"], 2000, HasVerifiedDefinitionEvidence: true)
    {
        FieldEvidenceByName = new Dictionary<string, LocalMetricFieldEvidence>(StringComparer.Ordinal)
        {
            ["DY"] = FieldEvidence("DY", "dy_forecast", "percent", "PR"),
            ["PE"] = FieldEvidence("PE", "pe_ttm", "x", "PR"),
            ["分红持续性"] = FieldEvidence("分红持续性", "dividend_continuity_v1", "descriptor", "not_applicable"),
            ["现金流"] = FieldEvidence("现金流", "cash_flow_quality_v1", "currency", "not_applicable"),
        },
    };
    var wrongDividendPlan = AutomaticAssessmentPlanner.Create(
        csiDividendEntry,
        IndexResearchProfileCatalog.For("000922", "红利价值"),
        "红利价值",
        LocalMetricCoverageSnapshot.Verified(new Dictionary<string, LocalMetricCoverage>(StringComparer.Ordinal) { ["000922"] = wrongDividendDefinitions }),
        LocalHistoricalCoverageSnapshot.Verified(new Dictionary<string, LocalHistoricalCoverage>(StringComparer.Ordinal) { ["000922"] = new("000922", "20200101", "20260814", 2000) }));
    Assert(!wrongDividendPlan.HasRequiredMetricCoverage && wrongDividendPlan.BlockingGates.Any(gate => gate.Contains("DY（需 dy_ttm）", StringComparison.Ordinal)),
        "a forecast or otherwise mismatched dividend-yield definition cannot satisfy the CSI Dividend DY_TTM gate");
    var verifiedDividendDefinitions = wrongDividendDefinitions with
    {
        FieldEvidenceByName = wrongDividendDefinitions.FieldEvidenceByName
            .ToDictionary(pair => pair.Key, pair => pair.Value, StringComparer.Ordinal)
            .Append(new KeyValuePair<string, LocalMetricFieldEvidence>("DY", FieldEvidence("DY", "dy_ttm", "percent", "PR")))
            .GroupBy(pair => pair.Key, StringComparer.Ordinal)
            .ToDictionary(group => group.Key, group => group.Last().Value, StringComparer.Ordinal),
    };
    var verifiedDividendPlan = AutomaticAssessmentPlanner.Create(
        csiDividendEntry,
        IndexResearchProfileCatalog.For("000922", "红利价值"),
        "红利价值",
        LocalMetricCoverageSnapshot.Verified(new Dictionary<string, LocalMetricCoverage>(StringComparer.Ordinal)
        {
            ["000922"] = verifiedDividendDefinitions,
        }),
        LocalHistoricalCoverageSnapshot.Verified(new Dictionary<string, LocalHistoricalCoverage>(StringComparer.Ordinal) { ["000922"] = new("000922", "20200101", "20260814", 2000) }));
    Assert(verifiedDividendPlan.HasRequiredMetricCoverage && !verifiedDividendPlan.IsFormalEvaluationEligible,
        "only the controlled DY_TTM definition closes the CSI Dividend field gate; the formal gate remains independent");
    var restrictedEvidenceMatrix = AssessmentEvidenceMatrixPlanner.Create("000922", verifiedDividendPlan, LocalMetricCoverageSnapshot.Restricted());
    Assert(restrictedEvidenceMatrix.Rows.Count == verifiedDividendPlan.RequiredMetrics.Count
        && restrictedEvidenceMatrix.Rows.All(row => row.StatusText == "覆盖摘要未校验"),
        "an unverified coverage envelope keeps every required index field restricted instead of inferring availability");
    var mismatchedEvidenceMatrix = AssessmentEvidenceMatrixPlanner.Create(
        "000922",
        verifiedDividendPlan,
        LocalMetricCoverageSnapshot.Verified(new Dictionary<string, LocalMetricCoverage>(StringComparer.Ordinal) { ["000922"] = wrongDividendDefinitions }));
    Assert(mismatchedEvidenceMatrix.Rows.Single(row => row.Metric == "DY").StatusText == "口径不匹配"
        && mismatchedEvidenceMatrix.SummaryText.Contains("口径不匹配", StringComparison.Ordinal),
        "a populated but forecast DY definition is visibly rejected for the CSI Dividend TTM route");
    var verifiedEvidenceMatrix = AssessmentEvidenceMatrixPlanner.Create(
        "000922",
        verifiedDividendPlan,
        LocalMetricCoverageSnapshot.Verified(new Dictionary<string, LocalMetricCoverage>(StringComparer.Ordinal)
        {
            ["000922"] = verifiedDividendDefinitions,
        }));
    Assert(verifiedEvidenceMatrix.Rows.All(row => row.StatusText == "定义已核验")
        && !verifiedEvidenceMatrix.Rows.Any(row => row.DetailText.Any(char.IsDigit)),
        "the per-index evidence matrix exposes only definition states, never values or an automatic valuation result");
    var failedContextResult = AutomaticAssessmentEngine.TryCalculate(syntheticFormalFinancialPlan, new[]
    {
        new AssessmentEvidence("PB", 70d, true),
        new AssessmentEvidence("ROE", null, false),
        new AssessmentEvidence("DY", 60d, true),
        new AssessmentEvidence("资本充足率", null, true),
    });
    Assert(!failedContextResult.IsCalculated && failedContextResult.PositionScore is null && failedContextResult.RestrictedReason.Contains("ROE", StringComparison.Ordinal),
        "a failed quality or cycle context gate suppresses the automatic position result");
    var sameDefinitionSeries = new HistoricalMetricSeries(
        "000951CSI", "PB", "pb-ttm-v1", new string('A', 64), new DateOnly(2026, 8, 14),
        new[]
        {
            new HistoricalMetricPoint(new DateOnly(2026, 8, 11), 0.8d),
            new HistoricalMetricPoint(new DateOnly(2026, 8, 12), 1.2d),
            new HistoricalMetricPoint(new DateOnly(2026, 8, 13), 1.2d),
            new HistoricalMetricPoint(new DateOnly(2026, 8, 14), 2.0d),
        });
    var percentile = HistoricalMetricPercentileCalculator.TryCalculate(sameDefinitionSeries, 4);
    Assert(percentile is { IsCalculated: true, Percentile: 87.5d, SampleCount: 4 },
        "per-index historical percentile uses the target metric's own same-definition series and mid-rank ties");
    var insufficientPercentile = HistoricalMetricPercentileCalculator.TryCalculate(sameDefinitionSeries, 5);
    Assert(!insufficientPercentile.IsCalculated && insufficientPercentile.Percentile is null,
        "historical percentile is unavailable instead of backfilled when the model sample requirement is not met");
    var duplicateDateSeries = sameDefinitionSeries with { Points = sameDefinitionSeries.Points.Append(new HistoricalMetricPoint(new DateOnly(2026, 8, 14), 2.1d)).ToArray() };
    Assert(!HistoricalMetricPercentileCalculator.TryCalculate(duplicateDateSeries, 4).IsCalculated,
        "duplicate or date-misaligned observations cannot enter an automatic assessment percentile");
    var healthcareEntry = new LocalCatalogEntry("000932CSI", "医药指数", "行业指数", "Restricted", "Restricted", "Restricted", "Catalog only");
    var healthcarePlan = AutomaticAssessmentPlanner.Create(healthcareEntry, IndexResearchProfileCatalog.For(healthcareEntry.CanonicalId, "医药行业"), "医药行业", planningMetrics, planningHistory);
    Assert(healthcarePlan.ModelFamily == "医药行业模型" && healthcarePlan.RequiredMetrics.Contains("PS"), "healthcare identity keeps its PS-capable assessment route");
    var exactDividendPlan = AutomaticAssessmentPlanner.Create(new LocalCatalogEntry("000922", "中证红利", "红利价值", "Restricted", "Restricted", "Restricted", "Catalog only"), IndexResearchProfileCatalog.For("000922", "红利价值"), "红利价值", planningMetrics, planningHistory);
    Assert(exactDividendPlan.RoutingBasis == "精确指数配置" && exactDividendPlan.ModelFamily == "红利模型 · 中证红利方案", "a registered exact identity wins over its broader category route");
    var categoryBroadPlan = AutomaticAssessmentPlanner.Create(new LocalCatalogEntry("000852CSI", "中证1000", "宽基指数", "Restricted", "Restricted", "Restricted", "Catalog only"), IndexResearchProfileCatalog.For("000852CSI", "宽基指数"), "宽基指数", planningMetrics, planningHistory);
    Assert(categoryBroadPlan.RoutingBasis == "受控目录分类" && categoryBroadPlan.ModelFamily == "宽基模型", "a signed catalogue category selects the broad-market route when no exact override exists");
    var diversifiedPlan = AutomaticAssessmentPlanner.Create(new LocalCatalogEntry("H11050CSI", "综合企业指数", "行业指数", "Restricted", "Restricted", "Restricted", "Catalog only"), IndexResearchProfileCatalog.For("H11050CSI", "综合企业"), "综合企业", planningMetrics, planningHistory);
    Assert(diversifiedPlan.ModelFamily == "综合企业模型" && diversifiedPlan.RequiredMetrics.Contains("PE") && diversifiedPlan.RequiredMetrics.Contains("PB") && diversifiedPlan.RequiredMetrics.Contains("ROE") && diversifiedPlan.RequiredMetrics.Contains("业务结构"), "diversified enterprise uses dedicated multi-metric and business-structure evidence");
    var commodityPlan = AutomaticAssessmentPlanner.Create(new LocalCatalogEntry("000999CSI", "商品指数", "商品", "Restricted", "Restricted", "Restricted", "Catalog only"), IndexResearchProfileCatalog.For("000999CSI", "商品"), "商品", planningMetrics, planningHistory);
    Assert(commodityPlan.ModelFamily == "商品模型" && commodityPlan.RequiredMetrics.Contains("价格区间") && commodityPlan.RequiredMetrics.Contains("供需") && commodityPlan.RequiredMetrics.Contains("实际利率") && !commodityPlan.RequiredMetrics.Contains("PE"), "commodity identity uses dedicated supply-demand and real-rate evidence instead of equity PE/PB");
    var strategyPlan = AutomaticAssessmentPlanner.Create(new LocalCatalogEntry("000803CSI", "策略指数", "价值与策略", "Restricted", "Restricted", "Restricted", "Catalog only"), IndexResearchProfileCatalog.For("000803CSI", "价值与策略"), "价值与策略", planningMetrics, planningHistory);
    Assert(strategyPlan.ModelFamily == "策略 / 因子模型" && strategyPlan.RequiredMetrics.Contains("因子定义") && strategyPlan.RequiredMetrics.Contains("调仓规则") && strategyPlan.RequiredMetrics.Contains("再平衡频率") && !strategyPlan.RequiredMetrics.Contains("PE"), "strategy identity uses dedicated factor evidence instead of a broad-market fallback");
    var strategyResult = AutomaticAssessmentEngine.TryCalculate(strategyPlan with { IsFormalEvaluationEligible = true }, new[]
    {
        new AssessmentEvidence("因子定义", null, true),
        new AssessmentEvidence("调仓规则", null, true),
        new AssessmentEvidence("再平衡频率", null, true),
        new AssessmentEvidence("点时数据", null, true),
    });
    Assert(!strategyResult.IsCalculated && strategyResult.RestrictedReason.Contains("定量估值结构", StringComparison.Ordinal),
        "factor routes do not manufacture an equity-style score before a dedicated quantitative policy is registered");
    Assert(financialPlan.AssessmentMethod.Contains("PB–ROE", StringComparison.Ordinal)
        && commodityPlan.AssessmentMethod.Contains("供需", StringComparison.Ordinal)
        && strategyPlan.AssessmentMethod.Contains("因子定义", StringComparison.Ordinal)
        && financialPlan.AssessmentMethod != commodityPlan.AssessmentMethod
        && commodityPlan.AssessmentMethod != strategyPlan.AssessmentMethod,
        "each model family publishes a distinct evidence-combination method instead of sharing one PE/PB formula");

    // Every registered family must retain its own reviewed component blueprint.
    // These are synthetic test percentiles only: they prove the model engine
    // honours each family\'s direction and weights, never that a real index is
    // eligible for formal valuation.
    var registeredModelKeys = new[]
    {
        "broad", "dividend-low-vol", "financial", "comprehensive", "healthcare",
        "consumer", "growth-tech", "new-energy", "cyclic-manufacturing",
        "strategy-factor", "overseas", "commodity", "fixed-income",
        "broad-csi300", "broad-csi500", "dividend-csi-dividend",
        "dividend-csi-low-vol", "media-csi",
    };
    foreach (var modelKey in registeredModelKeys)
    {
        Assert(AssessmentModelRegistry.TryResolve(modelKey, out var definition),
            $"{modelKey} keeps a hash-anchored automatic-assessment blueprint");
        Assert(definition.EvaluationComponents.Select(component => component.Metric)
                .OrderBy(metric => metric, StringComparer.Ordinal)
                .SequenceEqual(definition.RequiredMetrics.OrderBy(metric => metric, StringComparer.Ordinal)),
            $"{modelKey} blueprint covers exactly its required evidence, with no generic fallback field");

        var syntheticPlan = new AutomaticAssessmentPlan(
            definition.ModelFamily,
            "synthetic test only",
            AssessmentModelRegistry.ModelVersion,
            definition.RequiredMetrics,
            definition.MinimumHistoryPoints,
            definition.Guardrail,
            "synthetic test only",
            "synthetic test only",
            Array.Empty<string>(),
            true,
            true,
            true,
            true)
        {
            EvaluationComponents = definition.EvaluationComponents,
        };
        var indexedComponents = definition.EvaluationComponents
            .Select((component, index) => new { Component = component, Percentile = 17d + index * 13d })
            .ToArray();
        var syntheticEvidence = indexedComponents.Select(item => new AssessmentEvidence(
            item.Component.Metric,
            item.Component.Role == "valuation" ? item.Percentile : null,
            true));
        var result = AutomaticAssessmentEngine.TryCalculate(syntheticPlan, syntheticEvidence);
        var valuationComponents = indexedComponents.Where(item => item.Component.Role == "valuation").ToArray();
        if (valuationComponents.Length == 0)
        {
            Assert(!result.IsCalculated && result.PositionScore is null
                && result.RestrictedReason.Contains("定量估值结构", StringComparison.Ordinal),
                $"{modelKey} cannot invent an equity-style position before a quantitative policy is registered");
            continue;
        }

        var expectedScore = Math.Round(
            valuationComponents.Sum(item =>
                (item.Component.Direction == "lower_is_cheaper" ? item.Percentile : 100d - item.Percentile)
                * item.Component.WeightBps) / 10_000d,
            1,
            MidpointRounding.AwayFromZero);
        Assert(result is { IsCalculated: true, PositionScore: var score } && score == expectedScore,
            $"{modelKey} applies its own registered direction and weights instead of a shared PE/PB formula");
    }

    var unknownPlan = AutomaticAssessmentPlanner.Create(new LocalCatalogEntry("UNKNOWN", "未登记", "行业指数", "Restricted", "Restricted", "Restricted", "Catalog only"), IndexResearchProfileCatalog.For("UNKNOWN", "行业指数"), "行业指数", planningMetrics, planningHistory);
    Assert(unknownPlan.ModelFamily == "待模型登记", "unclassified identity remains formal-disabled instead of inheriting a generic valuation model");
    Assert(unknownPlan.AssessmentState == "待模型登记", "unclassified identity clearly reports the model-registration gate");
    Assert(!unknownPlan.IsModelRegistered && !unknownPlan.HasRequiredMetricCoverage && !unknownPlan.HasRequiredHistoricalCoverage && !unknownPlan.IsFormalEvaluationEligible, "unregistered identity cannot become ready through generic coverage");

    var registryDirectory = Path.Combine(testRoot, "assessment-model-registry");
    var registryPath = Path.Combine(registryDirectory, "assessment-model-registry.v1.json");
    var registryAnchorPath = Path.Combine(registryDirectory, "assessment-model-registry-trust-anchor.json");
    WriteAssessmentModelRegistry(registryPath, registryAnchorPath);
    var verifiedRegistry = AssessmentModelRegistry.Read(registryPath, registryAnchorPath);
    Assert(verifiedRegistry.TryGetValue("broad", out var verifiedBroadRule) && verifiedBroadRule.RequiredMetrics.SequenceEqual(["PE", "PB"]), "hash-anchored assessment registry loads controlled model evidence");
    File.AppendAllText(registryPath, " ");
    Assert(AssessmentModelRegistry.Read(registryPath, registryAnchorPath).Count == 0, "tampered assessment registry is rejected before model routing");
    WriteAssessmentModelRegistry(registryPath, registryAnchorPath);
    File.WriteAllText(registryAnchorPath, "{\"schema\":\"guanlan.desktop-assessment-model-registry-anchor.v1\",\"registrySha256\":\"BAD\"}");
    Assert(AssessmentModelRegistry.Read(registryPath, registryAnchorPath).Count == 0, "malformed assessment registry anchor is rejected before model routing");

    var routingDirectory = Path.Combine(testRoot, "assessment-routing-policy");
    Directory.CreateDirectory(routingDirectory);
    var routingPolicyPath = Path.Combine(routingDirectory, "assessment-routing-policy.v1.json");
    var routingAnchorPath = Path.Combine(routingDirectory, "assessment-routing-policy-trust-anchor.json");
    File.Copy(Path.Combine(AppContext.BaseDirectory, AssessmentRoutingPolicy.PolicyRelativePath), routingPolicyPath, true);
    File.Copy(Path.Combine(AppContext.BaseDirectory, AssessmentRoutingPolicy.TrustAnchorRelativePath), routingAnchorPath, true);
    Assert(AssessmentRoutingPolicy.Read(routingPolicyPath, routingAnchorPath).ExactRoutes.Count == 5,
        "hash-anchored assessment routing policy loads reviewed exact-index routes");
    File.AppendAllText(routingPolicyPath, " ");
    Assert(AssessmentRoutingPolicy.Read(routingPolicyPath, routingAnchorPath).ExactRoutes.Count == 0,
        "tampered assessment routing policy removes every route instead of falling back to a formula");
    File.Copy(Path.Combine(AppContext.BaseDirectory, AssessmentRoutingPolicy.PolicyRelativePath), routingPolicyPath, true);
    File.WriteAllText(routingAnchorPath, "{\"schema\":\"guanlan.desktop-assessment-routing-policy-anchor.v1\",\"policySha256\":\"BAD\"}");
    Assert(AssessmentRoutingPolicy.Read(routingPolicyPath, routingAnchorPath).CategoryRoutes.Count == 0,
        "malformed routing-policy anchor removes category routes before planning");

    var configuredCatalog = reader.ReadConfiguredSnapshot();
    Assert(configuredCatalog.IsVerifiedRestrictedCatalog && configuredCatalog.Entries.Count == 300, "packaged 300-index catalog remains hash-verified and complete");
    Assert(AssessmentModelRegistry.ConfiguredModelCount == 18, "packaged registry retains thirteen reusable families plus five exact representative-index definitions");
    Assert(AssessmentRoutingPolicy.ConfiguredExactRouteCount == 5 && AssessmentRoutingPolicy.ConfiguredCategoryRouteCount == 14,
        "packaged hash-anchored routing policy retains the reviewed exact and controlled-category routes");
    Assert(AssessmentRoutingPolicy.TryResolveExact("000922", out var dividendRoute) && dividendRoute == "dividend-csi-dividend"
        && AssessmentRoutingPolicy.TryResolveCategory("商品", out var commodityRoute) && commodityRoute == "commodity",
        "routing policy resolves exact and non-equity categories without a shared equity fallback");
    var configuredPlans = configuredCatalog.Entries
        .Select(entry =>
        {
            var category = VerifiedCatalogResearchTaxonomy.ResolveCategory(entry);
            return AutomaticAssessmentPlanner.Create(
                entry,
                IndexResearchProfileCatalog.For(entry.CanonicalId, category),
                category,
                LocalMetricCoverageSnapshot.Restricted(),
                LocalHistoricalCoverageSnapshot.Restricted());
        })
        .ToArray();
    Assert(configuredCatalog.Entries.Count(entry => entry.CanonicalId.Contains("930903", StringComparison.Ordinal)) == 1, "catalog retains exactly one visible restricted identity record for 930903");
    var packagedProhibitedEntry = configuredCatalog.Entries.Single(entry => entry.CanonicalId.Contains("930903", StringComparison.Ordinal));
    Assert(packagedProhibitedEntry is { MonitoringText: "受限", SourceText: "受限", ValuationText: "受限" }
        && packagedProhibitedEntry.ReasonText.Contains("身份永久禁配", StringComparison.Ordinal),
        "packaged 930903 catalog record is explicitly restricted before it reaches any research workflow");
    Assert(configuredPlans.Count(plan => plan.IsModelRegistered) == 299, "only the 299 permitted catalog identities map to controlled assessment model routes");
    Assert(configuredPlans.Single(plan => plan.AssessmentState == "身份禁配") is { ModelFamily: "身份禁配", IsModelRegistered: false, HasRequiredMetricCoverage: false, HasRequiredHistoricalCoverage: false }, "930903 stays visible as restricted but never enters assessment readiness");
    Assert(configuredPlans.All(plan => !plan.IsFormalEvaluationEligible), "model routing never opens a formal valuation without independent evidence gates");
    Assert(configuredPlans.Where(plan => plan.IsModelRegistered).All(plan => plan.ModelVersion == $"{AssessmentModelRegistry.ModelVersion}+{AutomaticAssessmentEngine.PositionSemanticsVersion}")
        && configuredPlans.Single(plan => plan.AssessmentState == "身份禁配").ModelVersion == $"{AssessmentModelRegistry.UnregisteredModelVersion}+{AutomaticAssessmentEngine.PositionSemanticsVersion}",
        "registered and prohibited identities expose distinct traceable model-version states");
    var configuredMethods = configuredPlans
        .Where(plan => plan.IsModelRegistered)
        .Select(plan => plan.AssessmentMethod)
        .ToArray();
    Assert(configuredMethods.All(method => !string.IsNullOrWhiteSpace(method))
        && configuredMethods.Distinct(StringComparer.Ordinal).Count() >= 10,
        "all 299 permitted identities expose a registered method and the current catalogue retains ten or more distinct category-appropriate methods");
    Assert(configuredPlans.Any(plan => plan.ModelFamily == "宽基模型")
        && configuredPlans.Any(plan => plan.ModelFamily == "红利 / 低波模型")
        && configuredPlans.Any(plan => plan.ModelFamily == "金融行业模型")
        && configuredPlans.Any(plan => plan.ModelFamily == "医药行业模型")
        && configuredPlans.Any(plan => plan.ModelFamily == "成长 / 科技主题模型")
        && configuredPlans.Any(plan => plan.ModelFamily == "策略 / 因子模型"), "current catalog keeps distinct broad, dividend, financial, healthcare, growth, and factor assessment routes");

    // The rollout manifest uses provider-facing identifiers while the signed
    // desktop catalog keeps their canonical forms. Pin the first expansion
    // cohort here so a future identifier-normalisation change cannot silently
    // drop a route or collapse the cohort into one generic valuation formula.
    var candidate20CanonicalIds = new[]
    {
        "000001SH", "000016SH", "000300", "000510SH", "000852SH", "000905", "399006SZ", "000688SH",
        "000922", "H30269", "000803CSI", "000841CSI", "000908CSI", "000909CSI", "000910CSI", "000912CSI",
        "000915CSI", "000950CSI", "000969CSI", "000972CSI",
    };
    var configuredEntryById = configuredCatalog.Entries.ToDictionary(entry => entry.CanonicalId, StringComparer.Ordinal);
    var candidate20Entries = candidate20CanonicalIds
        .Select(id => configuredEntryById.TryGetValue(id, out var entry) ? entry : null)
        .ToArray();
    Assert(candidate20Entries.All(entry => entry is not null),
        "candidate20 provider-facing identifiers retain their signed canonical catalog identities");
    var candidate20Plans = candidate20Entries
        .Select(entry =>
        {
            var category = VerifiedCatalogResearchTaxonomy.ResolveCategory(entry!);
            return AutomaticAssessmentPlanner.Create(
                entry!,
                IndexResearchProfileCatalog.For(entry!.CanonicalId, category),
                category,
                LocalMetricCoverageSnapshot.Restricted(),
                LocalHistoricalCoverageSnapshot.Restricted());
        })
        .ToArray();
    Assert(candidate20Plans.Length == 20
        && candidate20Plans.All(plan => plan.IsModelRegistered && !plan.IsFormalEvaluationEligible)
        && candidate20Plans.Select(plan => plan!.AssessmentRouteId).Distinct(StringComparer.Ordinal).Count() >= 5,
        "candidate20 retains all canonical identities, distinct controlled models, and closed formal-valuation gates");

    var permittedHistoryIds = configuredCatalog.Entries
        .Select(entry => entry.CanonicalId)
        .Where(id => !id.Contains("930903", StringComparison.Ordinal))
        .ToHashSet(StringComparer.Ordinal);
    var catalogHistoryReader = new LocalCatalogHistoricalPriceSnapshotReader();
    var packagedCatalogHistory = catalogHistoryReader.ReadConfiguredSnapshot(permittedHistoryIds);
    Assert(packagedCatalogHistory.IsVerified
        && packagedCatalogHistory.Series.Count is > 0 and <= 299
        && packagedCatalogHistory.Series.Keys.All(permittedHistoryIds.Contains)
        && packagedCatalogHistory.Series.Values.All(series => series.RetainedPointCount >= series.Points.Count && series.Points.Count is >= 2 and <= 240),
        "packaged catalog history is hash-verified, identity-bound, and explicitly down-sampled");
    Assert(!catalogHistoryReader.ReadConfiguredSnapshot(new HashSet<string>(permittedHistoryIds, StringComparer.Ordinal) { "930903" }).IsVerified,
        "catalog history rejects a caller set containing the prohibited 930903 identity");
    var marketDirectory = Path.Combine(testRoot, "monitoring-market");
    Directory.CreateDirectory(marketDirectory);
    var marketKey = RandomNumberGenerator.GetBytes(32);
    var protectedMarketKey = CurrentUserDpapi.Protect(marketKey);
    File.WriteAllText(
        Path.Combine(marketDirectory, "monitoring-status-key.dpapi.json"),
        JsonSerializer.Serialize(new { schema = "guanlan.desktop-monitoring-status-key.v1", protectedKeyBase64 = Convert.ToBase64String(protectedMarketKey) }),
        new UTF8Encoding(false));
    var marketNow = DateTimeOffset.UtcNow;
    var marketPayload = JsonSerializer.SerializeToUtf8Bytes(new
    {
        schema = "guanlan.desktop-monitoring-market.v1",
        generatedAt = marketNow.ToString("O"),
        expiresAt = marketNow.AddHours(1).ToString("O"),
        entries = new[] { new { canonicalId = "000300", dataDate = "20260814", close = 4100d, previousClose = 4000d, percentChange = 2.5d } },
    });
    File.WriteAllText(
        Path.Combine(marketDirectory, "monitoring-market.envelope.json"),
        JsonSerializer.Serialize(new
        {
            schema = "guanlan.desktop-monitoring-market-envelope.v1",
            payloadBase64 = Convert.ToBase64String(marketPayload),
            payloadSha256 = Convert.ToHexString(SHA256.HashData(marketPayload)).ToLowerInvariant(),
            hmacSha256 = Convert.ToHexString(HMACSHA256.HashData(marketKey, marketPayload)).ToLowerInvariant(),
        }),
        new UTF8Encoding(false));
    var marketReader = new LocalMonitoringMarketSnapshotReader();
    var verifiedMarket = marketReader.Read(marketDirectory, new HashSet<string>(StringComparer.Ordinal) { "000300" });
    Assert(verifiedMarket.IsVerified && verifiedMarket.Entries["000300"] is { Close: 4100d, PreviousClose: 4000d, PercentChange: 2.5d },
        "receipt-bound monitoring market snapshot is accepted only with its DPAPI/HMAC envelope");
    File.WriteAllText(
        Path.Combine(marketDirectory, "monitoring-market.envelope.json"),
        JsonSerializer.Serialize(new
        {
            schema = "guanlan.desktop-monitoring-market-envelope.v1",
            payloadBase64 = Convert.ToBase64String(marketPayload),
            payloadSha256 = Convert.ToHexString(SHA256.HashData(marketPayload)).ToLowerInvariant(),
            hmacSha256 = new string('0', 64),
        }),
        new UTF8Encoding(false));
    Assert(!marketReader.Read(marketDirectory, new HashSet<string>(StringComparer.Ordinal) { "000300" }).IsVerified,
        "tampered monitoring market snapshot is rejected before a current point is exposed");
    var isolatedCatalogHistoryDirectory = Path.Combine(testRoot, "catalog-history");
    Directory.CreateDirectory(isolatedCatalogHistoryDirectory);
    var packagedCatalogHistoryDirectory = Path.Combine(AppContext.BaseDirectory, "Configuration", "catalog_history_snapshot");
    var isolatedCatalogHistoryAnchor = Path.Combine(testRoot, "catalog-history-anchor.json");
    File.Copy(Path.Combine(packagedCatalogHistoryDirectory, "catalog-history.snapshot.json"), Path.Combine(isolatedCatalogHistoryDirectory, "catalog-history.snapshot.json"));
    File.Copy(Path.Combine(packagedCatalogHistoryDirectory, "catalog-history-manifest.json"), Path.Combine(isolatedCatalogHistoryDirectory, "catalog-history-manifest.json"));
    File.Copy(Path.Combine(AppContext.BaseDirectory, "Configuration", "local-catalog-history-trust-anchor.json"), isolatedCatalogHistoryAnchor);
    Assert(catalogHistoryReader.Read(isolatedCatalogHistoryDirectory, isolatedCatalogHistoryAnchor, permittedHistoryIds).IsVerified,
        "isolated catalog history copy remains valid before tampering");
    File.AppendAllText(Path.Combine(isolatedCatalogHistoryDirectory, "catalog-history.snapshot.json"), " ");
    Assert(!catalogHistoryReader.Read(isolatedCatalogHistoryDirectory, isolatedCatalogHistoryAnchor, permittedHistoryIds).IsVerified,
        "tampered catalog history is rejected before any curve is exposed");

    var monitoringDirectory = Path.Combine(testRoot, "monitoring-status");
    var now = DateTimeOffset.UtcNow;
    var currentChinaDate = TimeZoneInfo.ConvertTime(now, TimeZoneInfo.FindSystemTimeZoneById("China Standard Time")).ToString("yyyyMMdd");
    WriteMonitoringEnvelope(monitoringDirectory, now.AddMinutes(-1), now.AddHours(24), currentChinaDate);
    var monitoringReader = new LocalMonitoringStatusSnapshotReader();
    Assert(monitoringReader.Read(monitoringDirectory).IsVerified, "current signed monitoring status is accepted");

    var broaderMonitoringIds = new HashSet<string>(StringComparer.Ordinal)
    {
        "000300", "000905", "000922", "H30269", "399971", "000001SH",
    };
    WriteMonitoringEnvelope(monitoringDirectory, now.AddMinutes(-1), now.AddHours(24), currentChinaDate, broaderMonitoringIds);
    Assert(monitoringReader.Read(monitoringDirectory, broaderMonitoringIds).IsVerified,
        "a signed monitoring subset may expand under a separately verified catalogue allow-list");
    Assert(!monitoringReader.Read(monitoringDirectory).IsVerified,
        "the standalone first-five reader remains exact and does not silently broaden its trust set");

    var prohibitedMonitoringIds = new HashSet<string>(broaderMonitoringIds, StringComparer.Ordinal) { "930903" };
    WriteMonitoringEnvelope(monitoringDirectory, now.AddMinutes(-1), now.AddHours(24), currentChinaDate, prohibitedMonitoringIds);
    Assert(!monitoringReader.Read(monitoringDirectory, prohibitedMonitoringIds).IsVerified,
        "930903 is denied even when a signed envelope and caller-supplied set both contain it");

    WriteMonitoringEnvelope(monitoringDirectory, now.AddMinutes(-1), now.AddHours(24), currentChinaDate);

    WriteMonitoringEnvelope(monitoringDirectory, now.AddMinutes(6), now.AddHours(24), currentChinaDate);
    Assert(!monitoringReader.Read(monitoringDirectory).IsVerified, "future-generated monitoring status is rejected");

    WriteMonitoringEnvelope(monitoringDirectory, now.AddMinutes(-1), now.AddHours(24), TimeZoneInfo.ConvertTime(now, TimeZoneInfo.FindSystemTimeZoneById("China Standard Time")).AddDays(1).ToString("yyyyMMdd"));
    Assert(!monitoringReader.Read(monitoringDirectory).IsVerified, "future monitoring trade date is rejected");

    var researchEvidenceDirectory = Path.Combine(testRoot, "research-evidence");
    var researchEvidenceReader = new LocalResearchEvidenceSnapshotReader();
    var researchEvidenceIds = new HashSet<string>(StringComparer.Ordinal) { "000300", "000905" };
    Assert(researchEvidenceReader.Read(researchEvidenceDirectory, researchEvidenceIds).State == LocalResearchEvidenceState.Unavailable,
        "missing product and constituent evidence remains unavailable without a fabricated fallback");
    WriteResearchEvidenceEnvelope(researchEvidenceDirectory, now.AddMinutes(-1), now.AddHours(24), currentChinaDate, "000300");
    var verifiedResearchEvidence = researchEvidenceReader.Read(researchEvidenceDirectory, researchEvidenceIds);
    Assert(verifiedResearchEvidence.IsVerified
        && verifiedResearchEvidence.ProductMappings["000300"].EtfCount == 1
        && verifiedResearchEvidence.Constituents["000300"].ConstituentCount == 300
        && verifiedResearchEvidence.ConstituentSearchEntries.Count == 300
        && verifiedResearchEvidence.ConstituentSearchEntries.All(entry => entry.CanonicalId == "000300" && entry.AsOfDate == currentChinaDate),
        "signed identity-bound product and constituent coverage is accepted with bounded local constituent search metadata");
    var constituentSearchResults = GlobalResearchSearch.Suggest(searchEntries, verifiedResearchEvidence, "600000");
    Assert(constituentSearchResults.Count == 1
        && constituentSearchResults[0] is { Kind: GlobalResearchSearchResultKind.Constituent, Constituent.StockCode: "600000" }
        && !constituentSearchResults[0].DisplayText.Contains("权重", StringComparison.Ordinal)
        && !constituentSearchResults[0].DisplayText.Contains("来源", StringComparison.Ordinal),
        "global stock search returns only the reviewed constituent identity surface from a verified evidence envelope");
    var absentStockSearch = GlobalResearchSearch.Suggest(searchEntries, LocalResearchEvidenceSnapshot.Unavailable(), "600001");
    Assert(absentStockSearch.Count == 1
        && absentStockSearch[0].Kind == GlobalResearchSearchResultKind.RestrictedStock,
        "an unverified or absent constituent envelope returns a fixed restricted result instead of inventing stock data");
    WriteResearchEvidenceEnvelope(researchEvidenceDirectory, now.AddMinutes(-1), now.AddHours(24), currentChinaDate, "930903");
    Assert(!researchEvidenceReader.Read(researchEvidenceDirectory, researchEvidenceIds).IsVerified,
        "930903 is rejected from product and constituent evidence before the desktop can render it");
    WriteResearchEvidenceEnvelope(researchEvidenceDirectory, now.AddMinutes(-1), now.AddHours(24), TimeZoneInfo.ConvertTime(now, TimeZoneInfo.FindSystemTimeZoneById("China Standard Time")).AddDays(1).ToString("yyyyMMdd"), "000300");
    Assert(!researchEvidenceReader.Read(researchEvidenceDirectory, researchEvidenceIds).IsVerified,
        "future-dated product and constituent evidence is rejected");
    WriteResearchEvidenceEnvelope(researchEvidenceDirectory, now.AddMinutes(-1), now.AddHours(24), currentChinaDate, "000300");
    var tamperedResearchEnvelopePath = Path.Combine(researchEvidenceDirectory, "research-evidence.envelope.json");
    var tamperedResearchEnvelope = JsonSerializer.Deserialize<Dictionary<string, string>>(File.ReadAllText(tamperedResearchEnvelopePath, Encoding.UTF8))!;
    tamperedResearchEnvelope["hmacSha256"] = new string('0', 64);
    File.WriteAllText(tamperedResearchEnvelopePath, JsonSerializer.Serialize(tamperedResearchEnvelope), Encoding.UTF8);
    Assert(!researchEvidenceReader.Read(researchEvidenceDirectory, researchEvidenceIds).IsVerified,
        "tampered product and constituent evidence signature is rejected before desktop display");

    var runtimeMetricDirectory = Path.Combine(testRoot, "runtime-metric-coverage");
    var runtimeMetricReader = new LocalRuntimeMetricCoverageSnapshotReader();
    var runtimeMetricIds = new HashSet<string>(StringComparer.Ordinal) { "000300", "000905" };
    Assert(runtimeMetricReader.Read(runtimeMetricDirectory, runtimeMetricIds).State == LocalRuntimeMetricCoverageState.Unavailable,
        "missing runtime metric coverage remains unavailable so the packaged retained summary can be used");
    WriteRuntimeMetricCoverageEnvelope(runtimeMetricDirectory, now.AddMinutes(-1), now.AddHours(24), currentChinaDate, "000300");
    var verifiedRuntimeMetricCoverage = runtimeMetricReader.Read(runtimeMetricDirectory, runtimeMetricIds);
    Assert(verifiedRuntimeMetricCoverage.State == LocalRuntimeMetricCoverageState.Verified
        && verifiedRuntimeMetricCoverage.Snapshot.Entries["000300"].FieldNames.SequenceEqual(new[] { "PB", "PE" })
        && !verifiedRuntimeMetricCoverage.Snapshot.Entries["000300"].HasVerifiedDefinitionEvidence,
        "signed runtime metric coverage is accepted as retained coverage without opening an assessment input");
    WriteRuntimeMetricCoverageEnvelope(runtimeMetricDirectory, now.AddMinutes(-1), now.AddHours(24), currentChinaDate, "000300", includePerFieldCoverage: true);
    var verifiedRuntimeMetricCoverageV2 = runtimeMetricReader.Read(runtimeMetricDirectory, runtimeMetricIds);
    Assert(verifiedRuntimeMetricCoverageV2.State == LocalRuntimeMetricCoverageState.Verified
        && verifiedRuntimeMetricCoverageV2.Snapshot.Entries["000300"].FieldCoverageByName["PE"] is { RecordCount: 1 }
        && verifiedRuntimeMetricCoverageV2.Snapshot.Entries["000300"].FieldCoverageByName["PB"] is { RecordCount: 1 },
        "runtime metric coverage v2 exposes only per-field dates and counts without promoting valuation");
    WriteRuntimeMetricCoverageEnvelope(runtimeMetricDirectory, now.AddMinutes(-1), now.AddHours(24), currentChinaDate, "930903");
    Assert(runtimeMetricReader.Read(runtimeMetricDirectory, runtimeMetricIds).State == LocalRuntimeMetricCoverageState.Restricted,
        "930903 is rejected from runtime metric coverage before desktop display");
    WriteRuntimeMetricCoverageEnvelope(runtimeMetricDirectory, now.AddMinutes(-1), now.AddHours(24), TimeZoneInfo.ConvertTime(now, TimeZoneInfo.FindSystemTimeZoneById("China Standard Time")).AddDays(1).ToString("yyyyMMdd"), "000300");
    Assert(runtimeMetricReader.Read(runtimeMetricDirectory, runtimeMetricIds).State == LocalRuntimeMetricCoverageState.Restricted,
        "future-dated runtime metric coverage is rejected");
    WriteRuntimeMetricCoverageEnvelope(runtimeMetricDirectory, now.AddMinutes(-1), now.AddHours(24), currentChinaDate, "000300");
    var tamperedRuntimeMetricPath = Path.Combine(runtimeMetricDirectory, "metric-coverage.envelope.json");
    var tamperedRuntimeMetricEnvelope = JsonSerializer.Deserialize<Dictionary<string, string>>(File.ReadAllText(tamperedRuntimeMetricPath, Encoding.UTF8))!;
    tamperedRuntimeMetricEnvelope["hmacSha256"] = new string('0', 64);
    File.WriteAllText(tamperedRuntimeMetricPath, JsonSerializer.Serialize(tamperedRuntimeMetricEnvelope), Encoding.UTF8);
    Assert(runtimeMetricReader.Read(runtimeMetricDirectory, runtimeMetricIds).State == LocalRuntimeMetricCoverageState.Restricted,
        "tampered runtime metric coverage signature is rejected before desktop display");

    var retainedObservationDirectory = Path.Combine(testRoot, "retained-metric-observations");
    var retainedObservationReader = new LocalRetainedMetricObservationSnapshotReader();
    var retainedObservationIds = new HashSet<string>(StringComparer.Ordinal) { "000300", "000905" };
    Assert(retainedObservationReader.Read(retainedObservationDirectory, retainedObservationIds).State == LocalRetainedMetricObservationSnapshotState.Unavailable,
        "missing retained metric observations remain unavailable rather than creating unverified values");
    WriteRetainedMetricObservationEnvelope(retainedObservationDirectory, now.AddMinutes(-1), now.AddHours(24), currentChinaDate, "000300");
    var verifiedRetainedObservations = retainedObservationReader.Read(retainedObservationDirectory, retainedObservationIds);
    Assert(verifiedRetainedObservations.IsVerified
        && verifiedRetainedObservations.Entries["000300"].Select(item => item.Metric).SequenceEqual(new[] { "PB", "PE" })
        && verifiedRetainedObservations.Entries["000300"].All(item => item.State == "retained_definition_pending"),
        "signed retained PE/PB observations are visible only with their pending-definition state");
    WriteRetainedMetricObservationEnvelope(retainedObservationDirectory, now.AddMinutes(-1), now.AddHours(24), currentChinaDate, "930903");
    Assert(retainedObservationReader.Read(retainedObservationDirectory, retainedObservationIds).State == LocalRetainedMetricObservationSnapshotState.Restricted,
        "930903 is rejected from retained metric observations before desktop display");
    WriteRetainedMetricObservationEnvelope(retainedObservationDirectory, now.AddMinutes(-1), now.AddHours(24), TimeZoneInfo.ConvertTime(now, TimeZoneInfo.FindSystemTimeZoneById("China Standard Time")).AddDays(1).ToString("yyyyMMdd"), "000300");
    Assert(retainedObservationReader.Read(retainedObservationDirectory, retainedObservationIds).State == LocalRetainedMetricObservationSnapshotState.Restricted,
        "future-dated retained metric observations are rejected before values are exposed");
    WriteRetainedMetricObservationEnvelope(retainedObservationDirectory, now.AddMinutes(-1), now.AddHours(24), currentChinaDate, "000300");
    var tamperedRetainedObservationPath = Path.Combine(retainedObservationDirectory, "retained-metric-observations.envelope.json");
    var tamperedRetainedObservationEnvelope = JsonSerializer.Deserialize<Dictionary<string, string>>(File.ReadAllText(tamperedRetainedObservationPath, Encoding.UTF8))!;
    tamperedRetainedObservationEnvelope["hmacSha256"] = new string('0', 64);
    File.WriteAllText(tamperedRetainedObservationPath, JsonSerializer.Serialize(tamperedRetainedObservationEnvelope), Encoding.UTF8);
    Assert(retainedObservationReader.Read(retainedObservationDirectory, retainedObservationIds).State == LocalRetainedMetricObservationSnapshotState.Restricted,
        "tampered retained metric observations are rejected before values are exposed");

    var auditDirectory = Path.Combine(testRoot, "monitoring-audit");
    var auditReader = new LocalMonitoringAuditReader();
    WriteMonitoringAudit(auditDirectory, currentChinaDate, "pass", now.AddMinutes(-1), "", 0);
    Assert(auditReader.Read(auditDirectory).State == LocalMonitoringAuditState.Passed, "fixed-shape first-five monitoring audit pass is visible without opening valuation");
    WriteMonitoringAudit(auditDirectory, currentChinaDate, "fail", now.AddMinutes(-1), "batch_not_clean_success", 1, receiptCount: 0);
    Assert(auditReader.Read(auditDirectory).State == LocalMonitoringAuditState.Failed,
        "a fixed-shape failed audit with zero accepted receipts remains visible as failed and never as a pass");
    WriteMonitoringAudit(auditDirectory, currentChinaDate, "pass", now.AddMinutes(-1), "", 0);
    var olderAuditDate = TimeZoneInfo.ConvertTime(now, TimeZoneInfo.FindSystemTimeZoneById("China Standard Time")).AddDays(-1).ToString("yyyyMMdd");
    File.WriteAllText(Path.Combine(auditDirectory, $"first5-monitoring-audit-{olderAuditDate}-22222222-2222-2222-2222-222222222222.json"), "{}", Encoding.UTF8);
    Assert(auditReader.Read(auditDirectory).State == LocalMonitoringAuditState.Passed,
        "an older malformed audit record cannot erase a newer verified audit result");
    var currentMalformedAuditPath = Path.Combine(auditDirectory, $"first5-monitoring-audit-{currentChinaDate}-22222222-2222-2222-2222-222222222222.json");
    File.WriteAllText(currentMalformedAuditPath, "{}", Encoding.UTF8);
    Assert(auditReader.Read(auditDirectory).State == LocalMonitoringAuditState.Restricted,
        "a malformed audit record on the latest date remains fail-closed");
    File.Delete(currentMalformedAuditPath);
    WriteMonitoringAudit(auditDirectory, currentChinaDate, "pass", now.AddMinutes(6), "", 0);
    Assert(auditReader.Read(auditDirectory).State == LocalMonitoringAuditState.Restricted, "future-dated monitoring audit is rejected");
    var auditPath = Path.Combine(auditDirectory, $"first5-monitoring-audit-{currentChinaDate}-11111111-1111-1111-1111-111111111111.json");
    var auditTargetPath = Path.Combine(auditDirectory, "first5-monitoring-audit.target.json");
    File.Move(auditPath, auditTargetPath);
    File.CreateSymbolicLink(auditPath, auditTargetPath);
    Assert(auditReader.Read(auditDirectory).State == LocalMonitoringAuditState.Restricted, "reparse-point monitoring audit is rejected instead of treated as absent");

    var historyDirectory = Path.Combine(testRoot, "history");
    var historyAnchor = Path.Combine(testRoot, "history-trust-anchor.json");
    var chinaNow = TimeZoneInfo.ConvertTime(now, TimeZoneInfo.FindSystemTimeZoneById("China Standard Time"));
    WriteHistoricalBundle(historyDirectory, historyAnchor, chinaNow.AddDays(-1).ToString("yyyyMMdd"), chinaNow.ToString("yyyyMMdd"), now.AddMinutes(-1));
    var historicalReader = new LocalHistoricalPriceSnapshotReader();
    Assert(historicalReader.Read(historyDirectory, historyAnchor).IsVerified, "current signed historical snapshot is accepted");

    WriteHistoricalBundle(historyDirectory, historyAnchor, chinaNow.ToString("yyyyMMdd"), chinaNow.AddDays(1).ToString("yyyyMMdd"), now.AddMinutes(-1));
    Assert(!historicalReader.Read(historyDirectory, historyAnchor).IsVerified, "future historical point is rejected");

    WriteHistoricalBundle(historyDirectory, historyAnchor, chinaNow.AddDays(-1).ToString("yyyyMMdd"), chinaNow.ToString("yyyyMMdd"), now.AddMinutes(6));
    Assert(!historicalReader.Read(historyDirectory, historyAnchor).IsVerified, "future-generated historical snapshot is rejected");

    var coverageDirectory = Path.Combine(testRoot, "history-coverage");
    var coverageAnchor = Path.Combine(testRoot, "history-coverage-trust-anchor.json");
    WriteCoverageBundle(coverageDirectory, coverageAnchor, chinaNow.AddDays(-10).ToString("yyyyMMdd"), chinaNow.ToString("yyyyMMdd"), now.AddMinutes(-1));
    var coverageReader = new LocalHistoricalCoverageSnapshotReader();
    var verifiedCoverage = coverageReader.Read(coverageDirectory, coverageAnchor);
    Assert(verifiedCoverage.IsVerified && verifiedCoverage.Entries["000300"].PointCount == 12, "signed retained-history coverage is accepted without price data");

    WriteCoverageBundle(coverageDirectory, coverageAnchor, chinaNow.AddDays(-10).ToString("yyyyMMdd"), chinaNow.AddDays(1).ToString("yyyyMMdd"), now.AddMinutes(-1));
    Assert(!coverageReader.Read(coverageDirectory, coverageAnchor).IsVerified, "future retained-history coverage is rejected");

    var metricCoverageDirectory = Path.Combine(testRoot, "metric-coverage");
    var metricCoverageAnchor = Path.Combine(testRoot, "metric-coverage-trust-anchor.json");
    var metricCoverageReader = new LocalMetricCoverageSnapshotReader();
    WriteMetricCoverageBundle(metricCoverageDirectory, metricCoverageAnchor, verifiedDefinitionEvidence: false);
    var retainedMetricCoverage = metricCoverageReader.Read(metricCoverageDirectory, metricCoverageAnchor);
    Assert(retainedMetricCoverage.IsVerified
        && !retainedMetricCoverage.Entries["000300"].HasVerifiedDefinitionEvidence,
        "field-name-only metric coverage remains retained and cannot qualify an assessment input");
    WriteMetricCoverageBundle(metricCoverageDirectory, metricCoverageAnchor, verifiedDefinitionEvidence: true);
    var evidencedMetricCoverage = metricCoverageReader.Read(metricCoverageDirectory, metricCoverageAnchor);
    Assert(evidencedMetricCoverage.IsVerified
        && evidencedMetricCoverage.Entries["000300"].HasVerifiedDefinitionEvidence,
        "per-index field definition, unit, PR/TR and receipt evidence is accepted only in the strict v2 envelope");
    WriteMetricCoverageBundle(metricCoverageDirectory, metricCoverageAnchor, verifiedDefinitionEvidence: true, unit: "percent");
    Assert(!metricCoverageReader.Read(metricCoverageDirectory, metricCoverageAnchor).IsVerified,
        "a signed field-evidence envelope with the wrong metric unit is rejected");
    WriteMetricCoverageBundle(metricCoverageDirectory, metricCoverageAnchor, verifiedDefinitionEvidence: true, unit: "descriptor", fieldName: "低波因子有效性", priceVariant: "not_applicable");
    Assert(metricCoverageReader.Read(metricCoverageDirectory, metricCoverageAnchor).IsVerified,
        "dividend-low-vol factor-validity evidence is accepted only with its controlled descriptor unit");
    WriteMetricCoverageBundle(metricCoverageDirectory, metricCoverageAnchor, verifiedDefinitionEvidence: true, unit: "descriptor", fieldName: "盈利覆盖", priceVariant: "not_applicable");
    Assert(metricCoverageReader.Read(metricCoverageDirectory, metricCoverageAnchor).IsVerified,
        "media profitability-coverage evidence is accepted only with its controlled descriptor unit");

    var retainedMetricAuditDirectory = Path.Combine(testRoot, "retained-metric-audit");
    var retainedMetricAuditAnchor = Path.Combine(testRoot, "retained-metric-audit-trust-anchor.json");
    var retainedMetricAuditReader = new LocalRetainedMetricAuditReader();
    var retainedMetricAuditAllowed = new HashSet<string>(StringComparer.Ordinal) { "000300", "000905" };
    WriteRetainedMetricAuditBundle(retainedMetricAuditDirectory, retainedMetricAuditAnchor, invalidEligibility: false);
    var retainedMetricAudit = retainedMetricAuditReader.Read(retainedMetricAuditDirectory, retainedMetricAuditAnchor, retainedMetricAuditAllowed);
    Assert(retainedMetricAudit.IsVerified
        && retainedMetricAudit.EntriesByCanonicalId.TryGetValue("000300", out var retainedAuditEntries)
        && retainedAuditEntries.Count == 1
        && retainedAuditEntries[0].BlockingGates.Contains("per_row_receipt_digest_not_available", StringComparer.Ordinal),
        "retained metric audit exposes controlled blocking gates without promoting a field to valuation evidence");
    WriteRetainedMetricAuditBundle(retainedMetricAuditDirectory, retainedMetricAuditAnchor, invalidEligibility: true);
    Assert(!retainedMetricAuditReader.Read(retainedMetricAuditDirectory, retainedMetricAuditAnchor, retainedMetricAuditAllowed).IsVerified,
        "retained metric audit rejects any attempt to mark a legacy field as eligible");
    var packagedRetainedMetricAudit = retainedMetricAuditReader.ReadConfiguredSnapshot(
        new HashSet<string>(StringComparer.Ordinal) { "000300", "000905" });
    Assert(packagedRetainedMetricAudit.IsVerified
        && packagedRetainedMetricAudit.EntriesByCanonicalId.Values.SelectMany(items => items).All(item => item.BlockingGates.Contains("per_row_receipt_digest_not_available", StringComparer.Ordinal)),
        "current packaged retained-metric audit keeps every projected legacy field restricted");

    File.AppendAllText(snapshotPath, " ", Encoding.UTF8);
    Assert(reader.Read(testRoot, anchorPath).State == LocalCatalogSnapshotState.Restricted, "snapshot digest mismatch is rejected");

    WriteValidSnapshot(snapshotPath, includeUnexpectedMarketField: false, valuationState: "eligible", duplicateCanonicalId: false);
    WriteManifestAndAnchor(snapshotPath, manifestPath, anchorPath, DateTimeOffset.UtcNow.AddHours(1));
    Assert(reader.Read(testRoot, anchorPath).State == LocalCatalogSnapshotState.Restricted, "eligible valuation state is rejected");

    WriteValidSnapshot(snapshotPath, includeUnexpectedMarketField: false, valuationState: "restricted", duplicateCanonicalId: true);
    WriteManifestAndAnchor(snapshotPath, manifestPath, anchorPath, DateTimeOffset.UtcNow.AddHours(1));
    Assert(reader.Read(testRoot, anchorPath).State == LocalCatalogSnapshotState.Restricted, "duplicate canonical identifier is rejected");

    WriteValidSnapshot(snapshotPath, includeUnexpectedMarketField: false, valuationState: "restricted", duplicateCanonicalId: false);
    WriteManifestAndAnchor(snapshotPath, manifestPath, anchorPath, DateTimeOffset.UtcNow.AddMinutes(-1));
    Assert(reader.Read(testRoot, anchorPath).State == LocalCatalogSnapshotState.Restricted, "expired manifest is rejected");

    File.WriteAllText(anchorPath, "{\"schema\":\"guanlan.desktop-snapshot-trust-anchor.v1\",\"manifestSha256\":\"\"}", Encoding.UTF8);
    Assert(reader.Read(testRoot, anchorPath).State == LocalCatalogSnapshotState.Unconfigured, "empty trust anchor remains default deny");

    WriteValidSnapshot(snapshotPath, includeUnexpectedMarketField: false, valuationState: "restricted", duplicateCanonicalId: false);
    WriteManifestAndAnchor(snapshotPath, manifestPath, anchorPath, DateTimeOffset.UtcNow.AddHours(1));
    var linkedSnapshotDirectory = Path.Combine(testRoot, "linked-snapshot-directory");
    Directory.CreateSymbolicLink(linkedSnapshotDirectory, testRoot);
    Assert(reader.Read(linkedSnapshotDirectory, anchorPath).State == LocalCatalogSnapshotState.Restricted, "reparse-point snapshot directory is rejected");

    var manifestTargetPath = Path.Combine(testRoot, "snapshot-manifest.target.json");
    File.Move(manifestPath, manifestTargetPath);
    File.CreateSymbolicLink(manifestPath, manifestTargetPath);
    Assert(reader.Read(testRoot, anchorPath).State == LocalCatalogSnapshotState.Restricted, "reparse-point manifest file is rejected");

    File.Delete(manifestPath);
    File.Move(manifestTargetPath, manifestPath);
    var snapshotTargetPath = Path.Combine(testRoot, "catalog.snapshot.target.json");
    File.Move(snapshotPath, snapshotTargetPath);
    File.CreateSymbolicLink(snapshotPath, snapshotTargetPath);
    WriteManifestAndAnchor(
        snapshotTargetPath,
        manifestPath,
        anchorPath,
        DateTimeOffset.UtcNow.AddHours(1),
        Path.GetFileName(snapshotPath));
    Assert(reader.Read(testRoot, anchorPath).State == LocalCatalogSnapshotState.Restricted, "reparse-point snapshot file is rejected");

    File.Delete(snapshotPath);
    File.Move(snapshotTargetPath, snapshotPath);
    WriteManifestAndAnchor(snapshotPath, manifestPath, anchorPath, DateTimeOffset.UtcNow.AddHours(1), "../outside.json");
    Assert(reader.Read(testRoot, anchorPath).State == LocalCatalogSnapshotState.Restricted, "snapshot path escaping its configured directory is rejected");

    WriteManifestAndAnchor(snapshotPath, manifestPath, anchorPath, DateTimeOffset.UtcNow.AddHours(1));
    var anchorStoreDirectory = Path.Combine(testRoot, "anchor-store");
    Directory.CreateDirectory(anchorStoreDirectory);
    var storedAnchorPath = Path.Combine(anchorStoreDirectory, "trust-anchor.json");
    File.Copy(anchorPath, storedAnchorPath);
    var linkedAnchorDirectory = Path.Combine(testRoot, "linked-anchor-directory");
    Directory.CreateSymbolicLink(linkedAnchorDirectory, anchorStoreDirectory);
    Assert(
        reader.Read(testRoot, Path.Combine(linkedAnchorDirectory, "trust-anchor.json")).State == LocalCatalogSnapshotState.Restricted,
        "reparse-point parent directory of trust anchor is rejected");

    var linkedAnchorPath = Path.Combine(testRoot, "linked-trust-anchor.json");
    File.CreateSymbolicLink(linkedAnchorPath, anchorPath);
    Assert(reader.Read(testRoot, linkedAnchorPath).State == LocalCatalogSnapshotState.Restricted, "reparse-point trust anchor file is rejected");

    var backtestDigest = new string('a', 64);
    var backtestPrices = Enumerable.Range(0, 800)
        .Select(index => new PointInTimeMarketPoint(new DateOnly(2020, 1, 1).AddDays(index), 100d + (index * 0.1d)))
        .ToArray();
    var backtestSignals = new[]
    {
        new PointInTimeValuationSignal(backtestPrices[0].Date, 15d, "broad-csi300.v1", backtestDigest),
        new PointInTimeValuationSignal(backtestPrices[253].Date, 18d, "broad-csi300.v1", backtestDigest),
        new PointInTimeValuationSignal(backtestPrices[506].Date, 12d, "broad-csi300.v1", backtestDigest),
    };
    var formalBacktestRequest = new PointInTimeBacktestRequest(
        "000300",
        IsFormalValuationEligible: true,
        ModelVersion: "broad-csi300.v1",
        DefinitionLineageDigest: backtestDigest,
        PriceDefinitionId: "index-price-pr-v1",
        AsOfDate: backtestPrices[^1].Date,
        HoldingSessions: 252,
        BuyAtOrBelowPosition: 20d,
        MinimumCompletedTrades: 3,
        Signals: backtestSignals,
        MarketPoints: backtestPrices);
    var backtestResult = PointInTimeBacktestEngine.TryCalculate(formalBacktestRequest);
    Assert(backtestResult.IsCalculated
        && backtestResult.CompletedTrades == 3
        && backtestResult.Trades[0].EntryDate == backtestPrices[1].Date
        && backtestResult.Trades[0].ExitDate == backtestPrices[253].Date
        && backtestResult.Trades.Zip(backtestResult.Trades.Skip(1)).All(pair => pair.First.ExitDate < pair.Second.EntryDate),
        "point-in-time backtest enters on the next session and excludes overlapping holdings");
    Assert(backtestResult.AnnualizedReturn is not null
        && backtestResult.MaximumDrawdown is not null
        && backtestResult.SharpeRatio is not null,
        "point-in-time backtest calculates annualized return, daily equity drawdown and Sharpe only for completed samples");
    Assert(!PointInTimeBacktestEngine.TryCalculate(formalBacktestRequest with { IsFormalValuationEligible = false }).IsCalculated,
        "point-in-time backtest cannot bypass the formal valuation gate");
    Assert(!PointInTimeBacktestEngine.TryCalculate(formalBacktestRequest with
    {
        Signals = [.. backtestSignals, new PointInTimeValuationSignal(backtestPrices[^1].Date.AddDays(1), 10d, "broad-csi300.v1", backtestDigest)],
    }).IsCalculated,
        "future valuation signals are rejected instead of leaking into a local backtest");
    Assert(!PointInTimeBacktestEngine.TryCalculate(formalBacktestRequest with
    {
        Signals = backtestSignals.Select(signal => signal with { DefinitionLineageDigest = new string('b', 64) }).ToArray(),
    }).IsCalculated,
        "model-definition lineage mismatch is rejected before calculating a strategy result");

    TestMonitoringAuditCheckpointReader();
    TestMonitoringAuditDisplayPriority();
    TestMonitoringAuditCheckpointReaderBoundaries();
    Console.WriteLine("PASS: Local catalog snapshot reader fail-closed self-test.");
}
finally
{
    Directory.Delete(testRoot, recursive: true);
}

static void WriteValidSnapshot(
    string snapshotPath,
    bool includeUnexpectedMarketField,
    string valuationState,
    bool duplicateCanonicalId,
    string canonicalId = "000300",
    string monitoringState = "restricted",
    string sourceState = "restricted",
    string reasonCode = "formal_valuation_disabled")
{
    var entry = new Dictionary<string, object?>
    {
        ["canonicalId"] = canonicalId,
        ["displayName"] = "测试指数",
        ["category"] = "宽基",
        ["monitoringState"] = monitoringState,
        ["valuationState"] = valuationState,
        ["sourceState"] = sourceState,
        ["reasonCode"] = reasonCode,
    };

    if (includeUnexpectedMarketField)
    {
        entry["close"] = 999999;
    }

    var catalog = duplicateCanonicalId ? new[] { entry, new Dictionary<string, object?>(entry) } : new[] { entry };
    var payload = new Dictionary<string, object?>
    {
        ["schema"] = "guanlan.desktop-catalog-snapshot.v1",
        ["catalog"] = catalog,
    };
    File.WriteAllText(snapshotPath, JsonSerializer.Serialize(payload), Encoding.UTF8);
}

static void WriteManifestAndAnchor(
    string snapshotPath,
    string manifestPath,
    string anchorPath,
    DateTimeOffset expiresAt,
    string? snapshotFileName = null)
{
    using var snapshot = JsonDocument.Parse(File.ReadAllText(snapshotPath, Encoding.UTF8));
    var entryCount = snapshot.RootElement.GetProperty("catalog").GetArrayLength();
    var manifest = new Dictionary<string, object?>
    {
        ["schema"] = "guanlan.desktop-local-snapshot-manifest.v1",
        ["snapshotFile"] = snapshotFileName ?? Path.GetFileName(snapshotPath),
        ["snapshotSha256"] = Sha256(snapshotPath),
        ["createdAt"] = DateTimeOffset.UtcNow.AddMinutes(-1).ToString("O"),
        ["expiresAt"] = expiresAt.ToString("O"),
        ["entryCount"] = entryCount,
    };
    File.WriteAllText(manifestPath, JsonSerializer.Serialize(manifest), Encoding.UTF8);

    var anchor = new Dictionary<string, object?>
    {
        ["schema"] = "guanlan.desktop-snapshot-trust-anchor.v1",
        ["manifestSha256"] = Sha256(manifestPath),
    };
    File.WriteAllText(anchorPath, JsonSerializer.Serialize(anchor), Encoding.UTF8);
}

static string Sha256(string path) => Convert.ToHexString(SHA256.HashData(File.ReadAllBytes(path)));

static void WriteMonitoringAudit(string directory, string tradeDate, string status, DateTimeOffset completedAt, string errorCode, int exitCode, int receiptCount = 5)
{
    Directory.CreateDirectory(directory);
    var payload = new Dictionary<string, object?>
    {
        ["schema"] = "guanlan-first5-monitoring-audit-v1",
        ["batch_id"] = "11111111-1111-1111-1111-111111111111",
        ["trade_date"] = tradeDate,
        ["status"] = status,
        ["error_code"] = errorCode,
        ["exit_code"] = exitCode,
        ["completed_at"] = completedAt.ToString("O"),
        ["monitoring_only"] = true,
        ["formal_valuation"] = "disabled",
        ["route_count"] = 5,
        ["receipt_count"] = receiptCount,
        ["evidence_digest"] = new string('a', 64),
    };
    File.WriteAllText(Path.Combine(directory, $"first5-monitoring-audit-{tradeDate}-11111111-1111-1111-1111-111111111111.json"), JsonSerializer.Serialize(payload), Encoding.UTF8);
}

static void WriteRetainedMetricObservationEnvelope(
    string directory,
    DateTimeOffset generatedAt,
    DateTimeOffset expiresAt,
    string dataDate,
    string canonicalId)
{
    Directory.CreateDirectory(directory);
    var key = RandomNumberGenerator.GetBytes(32);
    var vault = new Dictionary<string, object?>
    {
        ["schema"] = "guanlan.desktop-monitoring-status-key.v1",
        ["protectedKeyBase64"] = Convert.ToBase64String(CurrentUserDpapi.Protect(key)),
    };
    File.WriteAllText(Path.Combine(directory, "monitoring-status-key.dpapi.json"), JsonSerializer.Serialize(vault), Encoding.UTF8);
    var payloadBody = new Dictionary<string, object?>
    {
        ["schema"] = "guanlan.desktop-retained-metric-observations.v1",
        ["generatedAt"] = generatedAt.ToString("O"),
        ["expiresAt"] = expiresAt.ToString("O"),
        ["entries"] = new[]
        {
            new Dictionary<string, object?>
            {
                ["canonicalId"] = canonicalId,
                ["observations"] = new[]
                {
                    new Dictionary<string, object?> { ["metric"] = "PE", ["dataDate"] = dataDate, ["value"] = 12.34d, ["state"] = "retained_definition_pending" },
                    new Dictionary<string, object?> { ["metric"] = "PB", ["dataDate"] = dataDate, ["value"] = 1.23d, ["state"] = "retained_definition_pending" },
                },
            },
        },
    };
    var payload = JsonSerializer.SerializeToUtf8Bytes(payloadBody);
    var envelope = new Dictionary<string, string>
    {
        ["schema"] = "guanlan.desktop-retained-metric-observations-envelope.v1",
        ["payloadBase64"] = Convert.ToBase64String(payload),
        ["payloadSha256"] = Convert.ToHexString(SHA256.HashData(payload)).ToLowerInvariant(),
        ["hmacSha256"] = Convert.ToHexString(HMACSHA256.HashData(key, payload)).ToLowerInvariant(),
    };
    File.WriteAllText(Path.Combine(directory, "retained-metric-observations.envelope.json"), JsonSerializer.Serialize(envelope), Encoding.UTF8);
}

static void WriteMonitoringEnvelope(    string directory,
    DateTimeOffset generatedAt,
    DateTimeOffset expiresAt,
    string targetTradeDate,
    IEnumerable<string>? canonicalIds = null)
{
    Directory.CreateDirectory(directory);
    var key = RandomNumberGenerator.GetBytes(32);
    var vault = new Dictionary<string, object?>
    {
        ["schema"] = "guanlan.desktop-monitoring-status-key.v1",
        ["protectedKeyBase64"] = Convert.ToBase64String(CurrentUserDpapi.Protect(key)),
    };
    File.WriteAllText(Path.Combine(directory, "monitoring-status-key.dpapi.json"), JsonSerializer.Serialize(vault), Encoding.UTF8);

    var ids = canonicalIds?.ToArray() ?? ["000300", "000905", "000922", "H30269", "399971"];
    var payloadBody = new Dictionary<string, object?>
    {
        ["schema"] = "guanlan.desktop-monitoring-status.v1",
        ["generatedAt"] = generatedAt.ToString("O"),
        ["expiresAt"] = expiresAt.ToString("O"),
        ["entries"] = ids.Select(id => new Dictionary<string, string>
        {
            ["canonicalId"] = id,
            ["monitoringState"] = "waiting",
            ["reasonCode"] = "monitoring_not_enabled",
            ["targetTradeDate"] = targetTradeDate,
        }).ToArray(),
    };
    var payload = JsonSerializer.SerializeToUtf8Bytes(payloadBody);
    var envelope = new Dictionary<string, string>
    {
        ["schema"] = "guanlan.desktop-monitoring-status-envelope.v1",
        ["payloadBase64"] = Convert.ToBase64String(payload),
        ["payloadSha256"] = Convert.ToHexString(SHA256.HashData(payload)).ToLowerInvariant(),
        ["hmacSha256"] = Convert.ToHexString(HMACSHA256.HashData(key, payload)).ToLowerInvariant(),
    };
    File.WriteAllText(Path.Combine(directory, "monitoring-status.envelope.json"), JsonSerializer.Serialize(envelope), Encoding.UTF8);
}

static void WriteResearchEvidenceEnvelope(
    string directory,
    DateTimeOffset generatedAt,
    DateTimeOffset expiresAt,
    string asOfDate,
    string canonicalId)
{
    Directory.CreateDirectory(directory);
    var key = RandomNumberGenerator.GetBytes(32);
    var vault = new Dictionary<string, object?>
    {
        ["schema"] = "guanlan.desktop-research-evidence-key.v1",
        ["protectedKeyBase64"] = Convert.ToBase64String(CurrentUserDpapi.Protect(key)),
    };
    File.WriteAllText(Path.Combine(directory, "research-evidence-key.dpapi.json"), JsonSerializer.Serialize(vault), Encoding.UTF8);
    var payloadBody = new Dictionary<string, object?>
    {
        ["schema"] = "guanlan.desktop-research-evidence.v2",
        ["generatedAt"] = generatedAt.ToString("O"),
        ["expiresAt"] = expiresAt.ToString("O"),
        ["products"] = new[]
        {
            new Dictionary<string, object?>
            {
                ["canonicalId"] = canonicalId,
                ["asOfDate"] = asOfDate,
                ["evidenceState"] = "verified",
                ["etfCount"] = 1,
                ["offExchangeFundCount"] = 1,
            },
        },
        ["constituents"] = new[]
        {
            new Dictionary<string, object?>
            {
                ["canonicalId"] = canonicalId,
                ["asOfDate"] = asOfDate,
                ["evidenceState"] = "verified",
                ["constituentCount"] = 300,
                ["industryCount"] = 20,
            },
        },
        ["constituentSearch"] = Enumerable.Range(0, 300)
            .Select(index => new Dictionary<string, object?>
            {
                ["canonicalId"] = canonicalId,
                ["asOfDate"] = asOfDate,
                ["stockCode"] = $"{600000 + index:D6}",
                ["stockName"] = $"样本成分{index + 1}",
                ["industry"] = "样本行业",
            })
            .ToArray(),
    };
    var payload = JsonSerializer.SerializeToUtf8Bytes(payloadBody);
    var envelope = new Dictionary<string, string>
    {
        ["schema"] = "guanlan.desktop-research-evidence-envelope.v1",
        ["payloadBase64"] = Convert.ToBase64String(payload),
        ["payloadSha256"] = Convert.ToHexString(SHA256.HashData(payload)).ToLowerInvariant(),
        ["hmacSha256"] = Convert.ToHexString(HMACSHA256.HashData(key, payload)).ToLowerInvariant(),
    };
    File.WriteAllText(Path.Combine(directory, "research-evidence.envelope.json"), JsonSerializer.Serialize(envelope), Encoding.UTF8);
}

static void WriteRuntimeMetricCoverageEnvelope(
    string directory,
    DateTimeOffset generatedAt,
    DateTimeOffset expiresAt,
    string asOfDate,
    string canonicalId,
    bool includePerFieldCoverage = false)
{
    Directory.CreateDirectory(directory);
    var key = RandomNumberGenerator.GetBytes(32);
    var vault = new Dictionary<string, object?>
    {
        ["schema"] = "guanlan.desktop-runtime-metrics-key.v1",
        ["protectedKeyBase64"] = Convert.ToBase64String(CurrentUserDpapi.Protect(key)),
    };
    File.WriteAllText(Path.Combine(directory, "metric-coverage-key.dpapi.json"), JsonSerializer.Serialize(vault), Encoding.UTF8);
    var entry = new Dictionary<string, object?>
    {
        ["canonicalId"] = canonicalId,
        ["metricsState"] = "retained_audit_pending",
        ["startDate"] = asOfDate,
        ["endDate"] = asOfDate,
        ["fieldNames"] = new[] { "PE", "PB" },
        ["recordCount"] = 2,
    };
    if (includePerFieldCoverage)
    {
        entry["fieldCoverage"] = new[]
        {
            new Dictionary<string, object?> { ["fieldName"] = "PE", ["startDate"] = asOfDate, ["endDate"] = asOfDate, ["recordCount"] = 1 },
            new Dictionary<string, object?> { ["fieldName"] = "PB", ["startDate"] = asOfDate, ["endDate"] = asOfDate, ["recordCount"] = 1 },
        };
    }
    var payloadBody = new Dictionary<string, object?>
    {
        ["schema"] = includePerFieldCoverage ? "guanlan.desktop-runtime-metrics.v2" : "guanlan.desktop-runtime-metrics.v1",
        ["generatedAt"] = generatedAt.ToString("O"),
        ["expiresAt"] = expiresAt.ToString("O"),
        ["entries"] = new[] { entry },
    };
    var payload = JsonSerializer.SerializeToUtf8Bytes(payloadBody);
    var envelope = new Dictionary<string, string>
    {
        ["schema"] = "guanlan.desktop-runtime-metrics-envelope.v1",
        ["payloadBase64"] = Convert.ToBase64String(payload),
        ["payloadSha256"] = Convert.ToHexString(SHA256.HashData(payload)).ToLowerInvariant(),
        ["hmacSha256"] = Convert.ToHexString(HMACSHA256.HashData(key, payload)).ToLowerInvariant(),
    };
    File.WriteAllText(Path.Combine(directory, "metric-coverage.envelope.json"), JsonSerializer.Serialize(envelope), Encoding.UTF8);
}

static void WriteHistoricalBundle(string directory, string anchorPath, string startDate, string endDate, DateTimeOffset createdAt)
{
    Directory.CreateDirectory(directory);
    var ids = new[] { "000300", "000905", "000922", "H30269", "399971" };
    var snapshotBody = new Dictionary<string, object?>
    {
        ["schema"] = "guanlan.desktop-first5-history-snapshot.v1",
        ["series"] = ids.Select((id, index) => new Dictionary<string, object?>
        {
            ["canonicalId"] = id,
            ["historyState"] = "retained_audit_pending",
            ["startDate"] = startDate,
            ["endDate"] = endDate,
            ["points"] = new[]
            {
                new Dictionary<string, object?> { ["date"] = startDate, ["close"] = 100d + index },
                new Dictionary<string, object?> { ["date"] = endDate, ["close"] = 101d + index },
            },
        }).ToArray(),
    };
    var snapshotPath = Path.Combine(directory, "first5-history.snapshot.json");
    File.WriteAllBytes(snapshotPath, JsonSerializer.SerializeToUtf8Bytes(snapshotBody));
    var manifestBody = new Dictionary<string, object?>
    {
        ["schema"] = "guanlan.desktop-first5-history-manifest.v1",
        ["snapshotFile"] = "first5-history.snapshot.json",
        ["snapshotSha256"] = Sha256(snapshotPath),
        ["createdAt"] = createdAt.ToString("O"),
        ["expiresAt"] = createdAt.AddHours(24).ToString("O"),
        ["seriesCount"] = 5,
    };
    var manifestPath = Path.Combine(directory, "first5-history-manifest.json");
    File.WriteAllBytes(manifestPath, JsonSerializer.SerializeToUtf8Bytes(manifestBody));
    var anchorBody = new Dictionary<string, object?>
    {
        ["schema"] = "guanlan.desktop-first5-history-trust-anchor.v1",
        ["manifestSha256"] = Sha256(manifestPath),
    };
    File.WriteAllBytes(anchorPath, JsonSerializer.SerializeToUtf8Bytes(anchorBody));
}

static void WriteAssessmentModelRegistry(string registryPath, string anchorPath)
{
    Directory.CreateDirectory(Path.GetDirectoryName(registryPath)!);
    var registryBody = new Dictionary<string, object?>
    {
        ["schema"] = "guanlan.desktop-assessment-model-registry.v1",
        ["rules"] = new[]
        {
            new Dictionary<string, object?>
            {
                ["key"] = "broad",
                ["modelFamily"] = "宽基模型",
                ["requiredMetrics"] = new[] { "PE", "PB" },
                ["minimumHistoryPoints"] = 1600,
                ["guardrail"] = "test guardrail",
                ["evaluationComponents"] = new[]
                {
                    new Dictionary<string, object?> { ["metric"] = "PE", ["role"] = "valuation", ["direction"] = "lower_is_cheaper", ["weightBps"] = 5_000 },
                    new Dictionary<string, object?> { ["metric"] = "PB", ["role"] = "valuation", ["direction"] = "lower_is_cheaper", ["weightBps"] = 5_000 },
                },
            },
        },
    };
    File.WriteAllBytes(registryPath, JsonSerializer.SerializeToUtf8Bytes(registryBody));
    var anchorBody = new Dictionary<string, object?>
    {
        ["schema"] = "guanlan.desktop-assessment-model-registry-anchor.v1",
        ["registrySha256"] = Sha256(registryPath),
    };
    File.WriteAllBytes(anchorPath, JsonSerializer.SerializeToUtf8Bytes(anchorBody));
}

static void WriteCoverageBundle(string directory, string anchorPath, string startDate, string endDate, DateTimeOffset createdAt)
{
    Directory.CreateDirectory(directory);
    var snapshotBody = new Dictionary<string, object?>
    {
        ["schema"] = "guanlan.desktop-history-coverage-snapshot.v1",
        ["entries"] = new[]
        {
            new Dictionary<string, object?>
            {
                ["canonicalId"] = "000300",
                ["historyState"] = "retained_audit_pending",
                ["startDate"] = startDate,
                ["endDate"] = endDate,
                ["pointCount"] = 12,
            },
        },
    };
    var snapshotPath = Path.Combine(directory, "history-coverage.snapshot.json");
    File.WriteAllBytes(snapshotPath, JsonSerializer.SerializeToUtf8Bytes(snapshotBody));
    var manifestBody = new Dictionary<string, object?>
    {
        ["schema"] = "guanlan.desktop-history-coverage-manifest.v1",
        ["snapshotFile"] = "history-coverage.snapshot.json",
        ["snapshotSha256"] = Sha256(snapshotPath),
        ["createdAt"] = createdAt.ToString("O"),
        ["expiresAt"] = createdAt.AddHours(24).ToString("O"),
        ["entryCount"] = 1,
    };
    var manifestPath = Path.Combine(directory, "history-coverage-manifest.json");
    File.WriteAllBytes(manifestPath, JsonSerializer.SerializeToUtf8Bytes(manifestBody));
    var anchorBody = new Dictionary<string, object?>
    {
        ["schema"] = "guanlan.desktop-history-coverage-trust-anchor.v1",
        ["manifestSha256"] = Sha256(manifestPath),
    };
    File.WriteAllBytes(anchorPath, JsonSerializer.SerializeToUtf8Bytes(anchorBody));
}

static void WriteRetainedMetricAuditBundle(string directory, string anchorPath, bool invalidEligibility)
{
    Directory.CreateDirectory(directory);
    var now = DateTimeOffset.UtcNow;
    var endDate = TimeZoneInfo.ConvertTime(now, TimeZoneInfo.FindSystemTimeZoneById("China Standard Time")).ToString("yyyyMMdd");
    var snapshotBody = new Dictionary<string, object?>
    {
        ["schema"] = "guanlan.retained-metric-evidence-audit.v1",
        ["generatedAt"] = now.ToString("O"),
        ["databaseSha256"] = new string('a', 64),
        ["entryCount"] = 1,
        ["formalValuationState"] = "restricted",
        ["entries"] = new[]
        {
            new Dictionary<string, object?>
            {
                ["canonicalId"] = "000300",
                ["fieldName"] = "PE",
                ["startDate"] = "20200101",
                ["endDate"] = endDate,
                ["recordCount"] = 1000,
                ["definitionShape"] = "stable",
                ["unitState"] = "unmapped",
                ["priceVariantState"] = "controlled",
                ["latestReceiptState"] = "missing",
                ["definitionEvidenceEligible"] = invalidEligibility,
                ["blockingGates"] = new[]
                {
                    "unit_not_mapped_to_controlled_definition",
                    "latest_receipt_missing",
                    "per_row_receipt_digest_not_available",
                },
            },
        },
    };
    var snapshotPath = Path.Combine(directory, "retained-metric-audit.snapshot.json");
    File.WriteAllBytes(snapshotPath, JsonSerializer.SerializeToUtf8Bytes(snapshotBody));
    var manifestBody = new Dictionary<string, object?>
    {
        ["schema"] = "guanlan.retained-metric-evidence-audit-manifest.v1",
        ["snapshotFile"] = "retained-metric-audit.snapshot.json",
        ["snapshotSha256"] = Sha256(snapshotPath),
        ["createdAt"] = now.AddMinutes(-1).ToString("O"),
        ["expiresAt"] = now.AddHours(1).ToString("O"),
        ["entryCount"] = 1,
    };
    var manifestPath = Path.Combine(directory, "retained-metric-audit-manifest.json");
    File.WriteAllBytes(manifestPath, JsonSerializer.SerializeToUtf8Bytes(manifestBody));
    File.WriteAllBytes(anchorPath, JsonSerializer.SerializeToUtf8Bytes(new Dictionary<string, object?>
    {
        ["schema"] = "guanlan.retained-metric-evidence-audit-trust-anchor.v1",
        ["manifestSha256"] = Sha256(manifestPath),
    }));
}

static void WriteMetricCoverageBundle(
    string directory,
    string anchorPath,
    bool verifiedDefinitionEvidence,
    string unit = "x",
    string fieldName = "PB",
    string priceVariant = "PR")
{
    Directory.CreateDirectory(directory);
    var now = DateTimeOffset.UtcNow;
    var startDate = "20200101";
    var endDate = TimeZoneInfo.ConvertTime(now, TimeZoneInfo.FindSystemTimeZoneById("China Standard Time")).ToString("yyyyMMdd");
    var entry = new Dictionary<string, object?>
    {
        ["canonicalId"] = "000300",
        ["metricsState"] = verifiedDefinitionEvidence ? "definition_receipt_verified" : "retained_audit_pending",
        ["startDate"] = startDate,
        ["endDate"] = endDate,
        ["fieldNames"] = new[] { fieldName },
        ["recordCount"] = 2000,
    };
    if (verifiedDefinitionEvidence)
    {
        entry["fieldEvidence"] = new[]
        {
            new Dictionary<string, string>
            {
                ["fieldName"] = fieldName,
                ["definitionId"] = fieldName == "PB" ? "pb-ttm-v1" : "controlled-descriptor-v1",
                ["unit"] = unit,
                ["priceVariant"] = priceVariant,
                ["sourceTier"] = "trusted_supplement",
                ["sourceReceiptDigest"] = new string('b', 64),
                ["observedDate"] = endDate,
            },
        };
    }
    var snapshotBody = new Dictionary<string, object?>
    {
        ["schema"] = verifiedDefinitionEvidence
            ? "guanlan.desktop-metrics-coverage-snapshot.v2"
            : "guanlan.desktop-metrics-coverage-snapshot.v1",
        ["entries"] = new[] { entry },
    };
    var snapshotPath = Path.Combine(directory, "metrics-coverage.snapshot.json");
    File.WriteAllBytes(snapshotPath, JsonSerializer.SerializeToUtf8Bytes(snapshotBody));
    var manifestBody = new Dictionary<string, object?>
    {
        ["schema"] = "guanlan.desktop-metrics-coverage-manifest.v1",
        ["snapshotFile"] = "metrics-coverage.snapshot.json",
        ["snapshotSha256"] = Sha256(snapshotPath),
        ["createdAt"] = now.AddMinutes(-1).ToString("O"),
        ["expiresAt"] = now.AddHours(1).ToString("O"),
        ["entryCount"] = 1,
    };
    var manifestPath = Path.Combine(directory, "metrics-coverage-manifest.json");
    File.WriteAllBytes(manifestPath, JsonSerializer.SerializeToUtf8Bytes(manifestBody));
    var anchorBody = new Dictionary<string, object?>
    {
        ["schema"] = "guanlan.desktop-metrics-coverage-trust-anchor.v1",
        ["manifestSha256"] = Sha256(manifestPath),
    };
    File.WriteAllBytes(anchorPath, JsonSerializer.SerializeToUtf8Bytes(anchorBody));
}


static void TestMonitoringAuditCheckpointReader()
{
    var directory = Path.Combine(Path.GetTempPath(), $"guanlan-first5-checkpoint-{Guid.NewGuid():N}");
    Directory.CreateDirectory(directory);
    try
    {
        var reader = new LocalMonitoringAuditCheckpointReader();
        Assert(reader.Read(directory).State == LocalMonitoringAuditCheckpointState.Unavailable,
            "missing first-five task checkpoint remains unavailable");

        var date = TimeZoneInfo.ConvertTimeBySystemTimeZoneId(DateTimeOffset.UtcNow, "China Standard Time").ToString("yyyyMMdd");
        var path = Path.Combine(directory, $"first5-task-checkpoint-{date}-{new string('a', 32)}.json");
        var checkpoint = new Dictionary<string, object?>
        {
            ["schema"] = "guanlan.first5-task-checkpoint-v1",
            ["trade_date"] = date,
            ["stage"] = "started",
            ["recorded_at"] = DateTimeOffset.UtcNow.ToString("O"),
            ["monitoring_only"] = true,
            ["formal_valuation"] = "disabled",
        };
        File.WriteAllBytes(path, JsonSerializer.SerializeToUtf8Bytes(checkpoint));
        var detected = reader.Read(directory);
        Assert(detected.State == LocalMonitoringAuditCheckpointState.Detected
            && detected.TradeDate == date
            && detected.StatusText.Contains("不代表审计通过", StringComparison.Ordinal),
            "a bounded natural-task start marker remains informational only");

        checkpoint["stage"] = "completed";
        File.WriteAllBytes(path, JsonSerializer.SerializeToUtf8Bytes(checkpoint));
        Assert(reader.Read(directory).State == LocalMonitoringAuditCheckpointState.Restricted,
            "a checkpoint with an unexpected stage fails closed");

        checkpoint["stage"] = "started";
        checkpoint["unexpected"] = "field";
        File.WriteAllBytes(path, JsonSerializer.SerializeToUtf8Bytes(checkpoint));
        Assert(reader.Read(directory).State == LocalMonitoringAuditCheckpointState.Restricted,
            "a checkpoint with an extra field fails closed");
        checkpoint.Remove("unexpected");

        checkpoint["formal_valuation"] = "enabled";
        File.WriteAllBytes(path, JsonSerializer.SerializeToUtf8Bytes(checkpoint));
        Assert(reader.Read(directory).State == LocalMonitoringAuditCheckpointState.Restricted,
            "a checkpoint attempting to loosen formal valuation fails closed");
    }
    finally
    {
        Directory.Delete(directory, recursive: true);
    }
}
static void TestMonitoringAuditDisplayPriority()
{
    var checkpoint = LocalMonitoringAuditCheckpointResult.Detected("20260828");
    var restricted = LocalMonitoringAuditResult.Restricted();
    Assert(MonitoringAuditDisplay.ResolveStatusText(restricted, checkpoint) == restricted.StatusText,
        "a restricted audit always overrides a task-start checkpoint in the UI");

    var olderFailedAudit = LocalMonitoringAuditResult.Failed("20260827", 5, 0, "batch_not_clean_success");
    Assert(MonitoringAuditDisplay.ResolveStatusText(olderFailedAudit, checkpoint) == checkpoint.StatusText,
        "a newer task checkpoint may only replace an older completed audit status");

    var sameDatePassedAudit = LocalMonitoringAuditResult.Passed("20260828", 5, 5);
    Assert(MonitoringAuditDisplay.ResolveStatusText(sameDatePassedAudit, checkpoint) == sameDatePassedAudit.StatusText,
        "a same-date fixed audit result overrides the informational checkpoint");

    var newerFailedAudit = LocalMonitoringAuditResult.Failed("20260829", 5, 0, "batch_not_clean_success");
    Assert(MonitoringAuditDisplay.ResolveStatusText(newerFailedAudit, checkpoint) == newerFailedAudit.StatusText,
        "a newer fixed audit result overrides an older checkpoint");

    var monitoring = LocalMonitoringStatusSnapshotResult.Verified(
        new Dictionary<string, LocalMonitoringStatus>(StringComparer.Ordinal)
        {
            ["000300"] = new("已更新（监测）", "状态已校验", "20260828"),
            ["000905"] = new("更新延迟", "保留上一有效值", "20260827"),
        },
        "状态更新时间：2026-08-28");
    var latestMonitoringDate = MonitoringAuditDisplay.ResolveLatestTargetTradeDate(monitoring);
    Assert(latestMonitoringDate == "20260828",
        "latest target date resolves from verified monitoring state only");

    var stalePassedAudit = LocalMonitoringAuditResult.Passed("20260821", 5, 5);
    var staleDisplay = MonitoringAuditDisplay.ResolveStatusText(
        stalePassedAudit,
        LocalMonitoringAuditCheckpointResult.Unavailable(),
        latestMonitoringDate);
    Assert(staleDisplay.Contains("尚未获得同日审计结果", StringComparison.Ordinal)
        && staleDisplay.Contains("2026-08-28", StringComparison.Ordinal),
        "a historical pass never represents the current monitoring batch as audited");

    var rollout = new LocalMonitoringRolloutStatus(
        "当前日更范围：5 条",
        "MVP20（20 条） 已准入，等待受控启动。");
    var staleGate = MonitoringRolloutGate.Resolve(rollout, stalePassedAudit, latestMonitoringDate);
    Assert(staleGate.DetailText.Contains("最新固定审计早于当前受信监测日期", StringComparison.Ordinal),
        "a stale historical pass keeps MVP20 restricted");

    var sameDateGate = MonitoringRolloutGate.Resolve(
        rollout,
        LocalMonitoringAuditResult.Passed("20260828", 5, 5),
        latestMonitoringDate);
    Assert(sameDateGate == rollout,
        "a same-date fixed pass preserves the configured rollout projection");
}
static void TestMonitoringAuditCheckpointReaderBoundaries()
{
    var reader = new LocalMonitoringAuditCheckpointReader();
    var chinaToday = TimeZoneInfo.ConvertTimeBySystemTimeZoneId(DateTimeOffset.UtcNow, "China Standard Time").Date;
    var futureDirectory = Path.Combine(Path.GetTempPath(), $"guanlan-first5-checkpoint-future-{Guid.NewGuid():N}");
    var largeDirectory = Path.Combine(Path.GetTempPath(), $"guanlan-first5-checkpoint-large-{Guid.NewGuid():N}");
    Directory.CreateDirectory(futureDirectory);
    Directory.CreateDirectory(largeDirectory);
    try
    {
        var futureDate = chinaToday.AddDays(1).ToString("yyyyMMdd");
        var futurePath = Path.Combine(futureDirectory, $"first5-task-checkpoint-{futureDate}-{new string('b', 32)}.json");
        var validFuture = new Dictionary<string, object?>
        {
            ["schema"] = "guanlan.first5-task-checkpoint-v1",
            ["trade_date"] = futureDate,
            ["stage"] = "started",
            ["recorded_at"] = DateTimeOffset.UtcNow.ToString("O"),
            ["monitoring_only"] = true,
            ["formal_valuation"] = "disabled",
        };
        File.WriteAllBytes(futurePath, JsonSerializer.SerializeToUtf8Bytes(validFuture));
        Assert(reader.Read(futureDirectory).State == LocalMonitoringAuditCheckpointState.Restricted,
            "a future-dated task checkpoint fails closed");

        var currentDate = chinaToday.ToString("yyyyMMdd");
        var largePath = Path.Combine(largeDirectory, $"first5-task-checkpoint-{currentDate}-{new string('c', 32)}.json");
        File.WriteAllBytes(largePath, new byte[4097]);
        Assert(reader.Read(largeDirectory).State == LocalMonitoringAuditCheckpointState.Restricted,
            "an oversized task checkpoint fails closed");
    }
    finally
    {
        Directory.Delete(futureDirectory, recursive: true);
        Directory.Delete(largeDirectory, recursive: true);
    }
}
static LocalMetricFieldEvidence FieldEvidence(string fieldName, string definitionId, string unit, string priceVariant) =>
    new(
        fieldName,
        definitionId,
        unit,
        priceVariant,
        "trusted_supplement",
        new string('c', 64),
        "20260814");

static void Assert(bool condition, string description)
{
    if (!condition)
    {
        throw new InvalidOperationException($"Assertion failed: {description}");
    }

    Console.WriteLine($"PASS: {description}");
}
