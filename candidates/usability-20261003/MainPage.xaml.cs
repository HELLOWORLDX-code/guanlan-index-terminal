using System.Diagnostics;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Dispatching;
using Microsoft.UI.Xaml.Input;
using Microsoft.UI.Xaml.Media;
using Microsoft.UI.Xaml.Shapes;
using System.Numerics;
using Microsoft.UI.Xaml.Hosting;
using Windows.Foundation;
using GuanlanDesktop.Models;
using GuanlanDesktop.Services;

// To learn more about WinUI, the WinUI project structure,
// and more about our project templates, see: http://aka.ms/winui-project-info.

namespace GuanlanDesktop;

/// <summary>
/// Native shell for the local research terminal. It deliberately does not connect to
/// data sources, update workers, AI providers, or valuation services in this phase.
/// </summary>
public sealed partial class MainPage : Page
{
    private readonly LocalCatalogSnapshotReader _localCatalogSnapshotReader = new();
    private readonly LocalMonitoringStatusSnapshotReader _localMonitoringStatusSnapshotReader = new();
    private readonly LocalMonitoringMarketSnapshotReader _localMonitoringMarketSnapshotReader = new();
    private readonly LocalMonitoringAuditReader _localMonitoringAuditReader = new();
    private readonly LocalMonitoringAuditCheckpointReader _localMonitoringAuditCheckpointReader = new();
    private readonly LocalHistoricalPriceSnapshotReader _localHistoricalPriceSnapshotReader = new();
    private readonly LocalCatalogHistoricalPriceSnapshotReader _localCatalogHistoricalPriceSnapshotReader = new();
    private string? _retainedHistoryVersion;
    private readonly LocalHistoricalCoverageSnapshotReader _localHistoricalCoverageSnapshotReader = new();
    private readonly LocalMetricCoverageSnapshotReader _localMetricCoverageSnapshotReader = new();
    private readonly LocalRetainedMetricAuditReader _localRetainedMetricAuditReader = new();
    private readonly LocalRuntimeMetricCoverageSnapshotReader _localRuntimeMetricCoverageSnapshotReader = new();
    private readonly LocalMetricSourceAdmissionReader _localMetricSourceAdmissionReader = new();
    private readonly LocalRetainedMetricObservationSnapshotReader _localRetainedMetricObservationSnapshotReader = new();
    private readonly LocalRuntimeMetricObservationSnapshotReader _localRuntimeMetricObservationSnapshotReader = new();
    private readonly LocalResearchEvidenceSnapshotReader _localResearchEvidenceSnapshotReader = new();
    private readonly LocalCandidateCollectionStatusReader _localCandidateCollectionStatusReader = new();
    private readonly LocalWatchlistService _localWatchlistService = new();
    private IReadOnlyList<LocalCatalogEntry> _baseCatalogEntries = [];
    private IReadOnlyList<LocalCatalogEntry> _verifiedCatalogEntries = [];
    private IReadOnlySet<string> _watchlist = new HashSet<string>(StringComparer.Ordinal);
    private LocalHistoricalPriceSnapshot _historicalPriceSnapshot = LocalHistoricalPriceSnapshot.Restricted();
    private LocalHistoricalCoverageSnapshot _historicalCoverageSnapshot = LocalHistoricalCoverageSnapshot.Restricted();
    private LocalMetricCoverageSnapshot _metricCoverageSnapshot = LocalMetricCoverageSnapshot.Restricted();
    private LocalMetricSourceAdmissionResult _metricSourceAdmission = LocalMetricSourceAdmissionResult.Unavailable();
    private LocalRetainedMetricObservationSnapshotResult _retainedMetricObservationSnapshot = LocalRetainedMetricObservationSnapshotResult.Unavailable();
    private LocalRuntimeMetricObservationSnapshotResult _runtimeMetricObservationSnapshot = LocalRuntimeMetricObservationSnapshotResult.Unavailable();
    private LocalRetainedMetricAuditSnapshot _retainedMetricAuditSnapshot = LocalRetainedMetricAuditSnapshot.Restricted();
    private LocalResearchEvidenceSnapshot _researchEvidenceSnapshot = LocalResearchEvidenceSnapshot.Unavailable();
    private LocalCandidateCollectionStatus _candidateCollectionStatus = LocalCandidateCollectionStatus.Unavailable();
    private bool _usesCompactShell;
    private LocalMonitoringStatusSnapshotResult _monitoringStatusSnapshot = LocalMonitoringStatusSnapshotResult.Unavailable();
    private LocalMonitoringMarketSnapshotResult _monitoringMarketSnapshot = LocalMonitoringMarketSnapshotResult.Unavailable();
    private LocalMonitoringAuditResult _monitoringAuditResult = LocalMonitoringAuditResult.Unavailable();
    private IReadOnlySet<string> _monitoringStatusAllowedIds = new HashSet<string>(StringComparer.Ordinal);
    private LocalHistoricalPriceSeries? _activeHistoricalSeries;
    private int _historyViewStartIndex;
    private int _historyViewEndIndex = -1;
    private Line? _historyCrosshairLine;
    private Ellipse? _historyCrosshairPoint;
    private Border? _historyHoverLabel;
    private int _fullHistoryViewStartIndex;
    private int _fullHistoryViewEndIndex = -1;
    private Line? _fullHistoryCrosshairLine;
    private Ellipse? _fullHistoryCrosshairPoint;
    private Border? _fullHistoryHoverLabel;
    private string? _selectedCanonicalId;
    private DispatcherTimer? _monitoringStatusRefreshTimer;
    private static readonly IReadOnlyDictionary<string, (string Title, string Detail, string Tag)> ModuleBoundaryBySection =
        new Dictionary<string, (string, string, string)>(StringComparer.Ordinal)
        {
            ["市场总览"] = ("受限总览：本地目录已验证", "当前展示已校验的指数身份、监测状态及经本机回执核验的点位；仅已准入路线可显示基础指标，正式估值与投资结论保持关闭。", "目录模式"),
            ["估值研究"] = ("估值研究", "正式估值：0 项开放。", "待审计"),
            ["指数研究"] = ("指数研究：仅可查看受限目录", "可查看身份、分类与模型范围；不展示未经验证的市场数据。", "身份模式"),
            ["策略回测"] = ("策略回测：尚未开放", "回测需要点时历史、次日执行假设和模型口径校验；当前不产生收益或胜率。", "历史门禁"),
            ["数据中心"] = ("数据中心：本地目录受控", "来源许可、字段单位、日期和回执完整性通过前，不会导入或展示数据。", "来源门禁"),
            ["研究报告"] = ("研究报告：尚未开放", "本地研究摘要只能解释已验证数据；在数据门禁通过前不生成投研结论。", "研究门禁"),
        };

    private static readonly string[] TargetAssetClassCategories =
    [
        "海外市场",
        "商品",
        "债券与现金",
    ];

    public MainPage()
    {
        InitializeComponent();
        DailyResearch.HistoryCoverageUpdated += (canonicalId, description) =>
        {
            if (NativeIdentityRestriction.IsRestricted(canonicalId)) return;
            _queriedHistoryCoverage[canonicalId] = description;
            if (!string.Equals(canonicalId, _selectedCanonicalId, StringComparison.Ordinal)) return;
            ResearchDataHistoryCoverage.Text = description;
            FullDetailHistoryRange.Text = description;
        };
        Loaded += MainPage_Loaded;
        Unloaded += MainPage_Unloaded;
    }

    // Session-local facts from the successful read-only daily query take priority
    // over packaged coverage metadata; neither implies verified valuation inputs.
    private readonly Dictionary<string, string> _queriedHistoryCoverage = new(StringComparer.Ordinal);

    private readonly LatestLoadGate _startupLoad = new();
    private LocalCatalogSnapshotResult _catalogSnapshot = LocalCatalogSnapshotResult.Unconfigured();
    private string? _preferredResearchCanonicalId;
    private bool _openingResearchEntry;
    private bool _showingPermanentIdentityRestriction;

    private void UpdateCatalogRecoveryState(bool isLoading = false)
    {
        if (!isLoading && _catalogSnapshot.IsVerifiedRestrictedCatalog && _showingPermanentIdentityRestriction)
        {
            CatalogRecoveryBar.IsOpen = true;
            CatalogRecoveryBar.Severity = InfoBarSeverity.Warning;
            CatalogRecoveryBar.Title = "身份永久禁配";
            CatalogRecoveryBar.Message = "930903 及其变种不能作为中证红利的别名或研究对象。请搜索中证红利（000922）。";
            RetryCatalogButton.IsEnabled = false;
            return;
        }
        CatalogRecoveryBar.IsOpen = isLoading || !_catalogSnapshot.IsVerifiedRestrictedCatalog;
        RetryCatalogButton.IsEnabled = !isLoading;
        CatalogEmptyState.Visibility = Visibility.Collapsed;
        CatalogRecoveryBar.Severity = isLoading ? InfoBarSeverity.Informational : InfoBarSeverity.Warning;
        CatalogRecoveryBar.Title = isLoading ? "正在校验本地目录"
            : _catalogSnapshot.IsExpired ? "目录身份缓存已过期" : "本地目录暂不可用";
        CatalogRecoveryBar.Message = isLoading ? "仅从本机读取已核验的数据，不会启动采集。"
            : _catalogSnapshot.IsExpired && _catalogSnapshot.CacheExpiresAt is { } expiry
                ? $"缓存有效期至 {expiry.ToLocalTime():yyyy-MM-dd HH:mm}。请先重新核验身份并受控发布，再重新读取；不会自动续期或改变行情日期。"
                : $"{_catalogSnapshot.StatusText} 请检查本机受信目录文件后重新读取。";
    }

    private void RetryCatalogButton_Click(object sender, RoutedEventArgs args)
    {
        if (!_startupLoad.IsLoading) MainPage_Loaded(this, new RoutedEventArgs());
    }

    private void RestoreCurrentResearchPage()
    {
        if (_openingResearchEntry || !ReferenceEquals(WorkspaceNavigation.SelectedItem, IndexResearchNavigationItem)) return;
        if (!_startupLoad.IsLoading && _catalogSnapshot.CacheExpiresAt is { } expiry
            && expiry <= DateTimeOffset.UtcNow)
        {
            MainPage_Loaded(this, new RoutedEventArgs());
            return;
        }
        if (_showingPermanentIdentityRestriction)
        {
            IndexResearchDetailPanel.Visibility = Visibility.Collapsed;
            UpdateCatalogRecoveryState();
            return;
        }
        var entry = CatalogResearchSelection.Resolve(_catalogSnapshot, _verifiedCatalogEntries,
            _startupLoad.IsLoading, _selectedCanonicalId ?? _preferredResearchCanonicalId, allowDefault: true);
        IndexResearchDetailPanel.Visibility = entry is null ? Visibility.Collapsed : Visibility.Visible;
        if (entry is not null && entry.CanonicalId != _selectedCanonicalId) ShowVerifiedEntry(entry);
    }

    private void ShowPermanentIdentityRestriction()
    {
        ClearIdentityRestrictedHistory();
        FullDetailFactsheet.ShowIndex(null);
        _selectedCanonicalId = _preferredResearchCanonicalId = null;
        IndexResearchDetailPanel.Visibility = Visibility.Collapsed;
        _showingPermanentIdentityRestriction = true;
        UpdateCatalogRecoveryState();
    }

    private bool OpenVerifiedResearchEntry(string canonicalId)
    {
        var entry = CatalogResearchSelection.Resolve(_catalogSnapshot, _verifiedCatalogEntries,
            _startupLoad.IsLoading, canonicalId, allowDefault: false);
        if (entry is null)
        {
            if (!_startupLoad.IsLoading && _catalogSnapshot.CacheExpiresAt is { } expiry
                && expiry <= DateTimeOffset.UtcNow)
            {
                MainPage_Loaded(this, new RoutedEventArgs());
                return false;
            }
            if (!_startupLoad.IsLoading && _catalogSnapshot.IsVerifiedRestrictedCatalog
                && canonicalId.Contains("930903", StringComparison.Ordinal)
                && _catalogSnapshot.Entries.Any(identity => identity.CanonicalId == canonicalId))
                ShowPermanentIdentityRestriction();
            return false;
        }
        _preferredResearchCanonicalId = entry.CanonicalId;
        // Navigation fires synchronously. Do not query the previous/default
        // index on the way to the user-selected one, or load the target twice.
        _openingResearchEntry = true;
        try { WorkspaceNavigation.SelectedItem = IndexResearchNavigationItem; }
        finally { _openingResearchEntry = false; }
        ShowVerifiedEntry(entry);
        return !_startupLoad.IsLoading && _selectedCanonicalId == entry.CanonicalId
            && IndexResearchDetailPanel.Visibility == Visibility.Visible;
    }

    private void ClearCatalogDependentState()
    {
        _showingPermanentIdentityRestriction = false;
        _catalogSnapshot = LocalCatalogSnapshotResult.Unconfigured();
        _baseCatalogEntries = [];
        _verifiedCatalogEntries = [];
        _monitoringStatusAllowedIds = new HashSet<string>(StringComparer.Ordinal);
        _watchlist = new HashSet<string>(StringComparer.Ordinal);
        _selectedCanonicalId = null;
        _queriedHistoryCoverage.Clear();
        _monitoringStatusSnapshot = LocalMonitoringStatusSnapshotResult.Unavailable();
        _monitoringMarketSnapshot = LocalMonitoringMarketSnapshotResult.Unavailable();
        _runtimeMetricObservationSnapshot = LocalRuntimeMetricObservationSnapshotResult.Unavailable();
        _retainedMetricObservationSnapshot = LocalRetainedMetricObservationSnapshotResult.Unavailable();
        _researchEvidenceSnapshot = LocalResearchEvidenceSnapshot.Unavailable();
        _historicalPriceSnapshot = LocalHistoricalPriceSnapshot.Restricted();
        _historicalCoverageSnapshot = LocalHistoricalCoverageSnapshot.Restricted();
        _metricCoverageSnapshot = LocalMetricCoverageSnapshot.Restricted();
        _retainedMetricAuditSnapshot = LocalRetainedMetricAuditSnapshot.Restricted();
        _metricSourceAdmission = LocalMetricSourceAdmissionResult.Unavailable();
        _retainedHistoryVersion = null;
        CatalogList.ItemsSource = null;
        WatchlistList.ItemsSource = null;
        DataCenterMonitoringList.ItemsSource = null;
        DataCenterAssessmentList.ItemsSource = null;
        DataCompletionList.ItemsSource = null;
        AssessmentModelFactoryList.ItemsSource = null;
        ScreenshotIndexRequestList.ItemsSource = null;
        GlobalSearchBox.ItemsSource = null;
        SelectedIndexHistoricalValuationFieldRows.ItemsSource = null;
        FullDetailHistoricalValuationFieldRows.ItemsSource = null;
        SelectedIndexEvidenceMatrixRows.ItemsSource = null;
        SelectedIndexResearchEvidenceMatrixRows.ItemsSource = null;
        ClearIdentityRestrictedHistory();
        FullDetailFactsheet.ShowIndex(null);
        FullDetailMarket.Text = FullDetailMarketDate.Text = "";
        DailyResearch.SetQuoteHeader("", null);
        IndexResearchDetailPanel.Visibility = Visibility.Collapsed;
        CatalogNoMatches.Visibility = Visibility.Collapsed;
        CatalogAvailabilitySummary.Text = "估值指标读取中";
        LocalResearchBriefTitle.Text = "本地数据正在校验";
        LocalResearchBrief.Text = LocalResearchAnswer.Text = "";
        DashboardFeaturedIndexOne.IsEnabled = DashboardFeaturedIndexTwo.IsEnabled = DashboardFeaturedIndexThree.IsEnabled = false;
    }

    private async void MainPage_Loaded(object sender, RoutedEventArgs args)
    {
        var ticket = _startupLoad.Begin();
        _monitoringStatusRefreshTimer?.Stop();
        if (_selectedCanonicalId is not null) _preferredResearchCanonicalId = _selectedCanonicalId;
        ClearCatalogDependentState();
        UpdateCatalogRecoveryState(isLoading: true);
        StartupProgress.Visibility = Visibility.Visible;
        StartupProgress.IsActive = true;
        CatalogFilterSummary.Text = "正在读取本地数据…";
        DesktopStartupSnapshot snapshot;
        try
        {
            snapshot = await Task.Run(DesktopStartupSnapshot.Read);
        }
        catch
        {
            if (!_startupLoad.Complete(ticket)) return;
            StartupProgress.IsActive = false;
            StartupProgress.Visibility = Visibility.Collapsed;
            CatalogFilterSummary.Text = "本地数据暂不可用，稍后自动重试";
            ClearCatalogDependentState();
            _catalogSnapshot = LocalCatalogSnapshotResult.Restricted();
            UpdateCatalogRecoveryState();
            CatalogAvailabilitySummary.Text = "估值指标暂不可用";
            IndexResearchDetailPanel.Visibility = Visibility.Collapsed;
            StartMonitoringStatusRefreshTimer();
            return;
        }
        if (!_startupLoad.Complete(ticket)) return;
        StartupProgress.IsActive = false;
        StartupProgress.Visibility = Visibility.Collapsed;
        var result = snapshot.Catalog;
        _monitoringStatusAllowedIds = snapshot.AllowedIds;
        if (!result.IsVerifiedRestrictedCatalog)
        {
            ClearCatalogDependentState();
            CatalogList.Visibility = Visibility.Collapsed;
            IndexResearchDetailPanel.Visibility = Visibility.Collapsed;
        }
        _catalogSnapshot = result;
        UpdateCatalogRecoveryState();
        var monitoringResult = snapshot.Status;
        _monitoringStatusSnapshot = monitoringResult;
        _monitoringMarketSnapshot = snapshot.Market;
        var monitoringAuditResult = snapshot.Audit;
        _monitoringAuditResult = monitoringAuditResult;
        var monitoringAuditCheckpoint = snapshot.Checkpoint;
        _historicalPriceSnapshot = snapshot.History;
        _historicalCoverageSnapshot = snapshot.HistoryCoverage;
        _retainedHistoryVersion = snapshot.HistoryVersion;
        _metricSourceAdmission = snapshot.Admission;
        _metricCoverageSnapshot = snapshot.MetricCoverage;
        _retainedMetricObservationSnapshot = snapshot.RetainedMetrics;
        _runtimeMetricObservationSnapshot = snapshot.RuntimeMetrics;
        _retainedMetricAuditSnapshot = snapshot.MetricAudit;
        _researchEvidenceSnapshot = snapshot.Research;
        _candidateCollectionStatus = snapshot.Candidates;
        SnapshotBoundaryStatus.Text = $"本地目录校验：{result.StatusText}";
        DataCenterCatalogCount.Text = result.IsVerifiedRestrictedCatalog
            ? $"{result.Entries.Count:N0} 个已验证身份"
            : "目录完整性未通过";
        DataCenterResearchCategoryStatus.Text = result.IsVerifiedRestrictedCatalog
            ? $"{VerifiedCatalogSearch.SummarizeCategories(result.Entries, []).Count:N0} 个保守研究分类"
            : "研究分类未启用";
        DataCenterCatalogueScopeStatus.Text = BuildCatalogueScopeStatus(result);
        DataCenterFirstFiveHistoryStatus.Text = _historicalPriceSnapshot.IsVerified
            ? $"{_historicalPriceSnapshot.Series.Count} 条序列 / {_historicalPriceSnapshot.Series.Values.Sum(series => series.RetainedPointCount):N0} 个已保留交易日点位 / 历史保留截至 {FormatDate(_historicalPriceSnapshot.Series.Values.Max(series => series.EndDate))}"
            : "历史点位完整性未通过";
        DataCenterHistoryCoverageStatus.Text = _historicalCoverageSnapshot.IsVerified
            ? $"{_historicalCoverageSnapshot.Entries.Count:N0} 个身份 / {_historicalCoverageSnapshot.Entries.Values.Sum(entry => entry.PointCount):N0} 个已保留点位 / 历史保留截至 {FormatDate(_historicalCoverageSnapshot.Entries.Values.Max(entry => entry.EndDate))}"
            : "历史覆盖完整性未通过";
        UpdateMetricCoverageStatus();
        UpdateResearchEvidenceStatus();
        DataCenterAutomaticAssessmentStatus.Text = result.IsVerifiedRestrictedCatalog
            ? BuildAutomaticAssessmentPortfolioStatus(result.Entries)
            : "自动评估准备度未启用";
        DataCenterFormalValuationStatus.Text = "0 个已开放";
        DataCenterMonitoringAuditStatus.Text = MonitoringAuditDisplay.ResolveStatusText(monitoringAuditResult, monitoringAuditCheckpoint, MonitoringAuditDisplay.ResolveLatestTargetTradeDate(monitoringResult));
        DashboardHeadline.Text = result.IsVerifiedRestrictedCatalog
            ? "常看指数"
            : "研究目录待校验";
        DashboardSummary.Text = result.IsVerifiedRestrictedCatalog
            ? "行情 · 估值 · 成分"
            : "目录校验未通过时，不展示市场数据、估值评分或投资判断。";
        DashboardCatalogValue.Text = result.IsVerifiedRestrictedCatalog
            ? result.Entries.Count.ToString("N0")
            : "—";
        DashboardCatalogStatus.Text = result.IsVerifiedRestrictedCatalog
            ? "已验证目录身份"
            : "目录完整性未通过";
        CatalogDirectoryCount.Text = DashboardCatalogValue.Text;
        CatalogDirectoryState.Text = DashboardCatalogStatus.Text;
        CatalogDirectoryState.Text = "个指数";
        if (_historicalPriceSnapshot.IsVerified && _historicalCoverageSnapshot.IsVerified)
        {
            DashboardHistoryValue.Text = _historicalCoverageSnapshot.Entries.Count.ToString("N0");
            DashboardHistoryStatus.Text = $"个身份 · {_historicalCoverageSnapshot.Entries.Values.Sum(item => item.PointCount):N0} 条保留历史 · 截至 {FormatDate(_historicalCoverageSnapshot.Entries.Values.Max(item => item.EndDate))}";
        }
        else if (_historicalPriceSnapshot.IsVerified)
        {
            DashboardHistoryValue.Text = _historicalPriceSnapshot.Series.Count.ToString("N0");
            DashboardHistoryStatus.Text = $"条序列 · {_historicalPriceSnapshot.Series.Values.Sum(series => series.RetainedPointCount):N0} 条保留历史 · 截至 {FormatDate(_historicalPriceSnapshot.Series.Values.Max(series => series.EndDate))}";
        }
        else
        {
            DashboardHistoryValue.Text = "—";
            DashboardHistoryStatus.Text = "历史记录完整性未通过";
        }
        DashboardFormalValuationStatus.Text = "正式估值 · 0 项开放";
        UpdateDashboardFeaturedEntries(result.Entries);
        // A restricted startup must keep checking: a valid catalogue can be
        // republished in the background after this window was opened.
        StartMonitoringStatusRefreshTimer();

        if (!result.IsVerifiedRestrictedCatalog)
        {
            UpdateReportsPanel();
            ApplyMonitoringStatusResult(monitoringResult);
            CatalogAvailabilitySummary.Text = "目录未校验，估值指标不可用";
            return;
        }

        CatalogPanelTitle.Text = "已验证的受限本地指数目录";
        CatalogEmptyState.Visibility = Visibility.Collapsed;
        _baseCatalogEntries = result.Entries;
        _verifiedCatalogEntries = ApplyMonitoringStatus(_baseCatalogEntries, monitoringResult)
            .Select(NativeIdentityRestriction.Present).ToArray();
        UpdateDashboardFeaturedEntries(_verifiedCatalogEntries);
        UpdateDashboardDataCompletionSummary();
        RefreshScreenshotIndexResearchRequests();
        _watchlist = _localWatchlistService.Read(AllowedCanonicalIds());
        PopulateCatalogCategories();
        ApplyCatalogCategoryFilter();
        UpdateReportsPanel();
        CatalogList.Visibility = Visibility.Visible;
        UpdateIndexResearchDetailLayout(ShellRoot.ActualWidth);
        RestoreCurrentResearchPage();
        ApplyMonitoringStatusResult(monitoringResult);
        StartMonitoringStatusRefreshTimer();
    }

    /// <summary>
    /// Keeps the dashboard focused on the next evidence work rather than implying that
    /// retained history or a monitoring record is a formal valuation.  This is a local
    /// projection only; it does not open SQLite, run an update, or enable any model.
    /// </summary>
    private void UpdateDashboardDataCompletionSummary()
    {
        if (_verifiedCatalogEntries.Count == 0)
        {
            DashboardGapStatus.Text = "逐指数缺口：本地目录尚未通过完整性校验；不生成补齐优先级。";
            return;
        }

        var historyCovered = _historicalCoverageSnapshot.IsVerified
            ? _historicalCoverageSnapshot.Entries.Count
            : 0;
        var metricCovered = _metricCoverageSnapshot.IsVerified
            ? _metricCoverageSnapshot.Entries.Count
            : 0;
        var productEvidence = _researchEvidenceSnapshot.IsVerified
            ? _researchEvidenceSnapshot.ProductMappings.Count
            : 0;
        var constituentEvidence = _researchEvidenceSnapshot.IsVerified
            ? _researchEvidenceSnapshot.Constituents.Count
            : 0;

        DashboardGapStatus.Text =
            $"优先完成首批五监测审计，再按分类模型补齐字段、历史与资料证据。当前：{_verifiedCatalogEntries.Count:N0} 条受信身份、{historyCovered:N0} 条历史覆盖、{metricCovered:N0} 条保留基础指标覆盖、产品/成分证据 {productEvidence:N0}/{constituentEvidence:N0}；基础指标只对已准入路线监测，正式估值仍为 0。";
    }

    private void OpenDataCompletionButton_Click(object sender, RoutedEventArgs args)
    {
        WorkspaceNavigation.SelectedItem = WorkspaceNavigation.MenuItems.OfType<NavigationViewItem>()
            .FirstOrDefault(item => string.Equals(item.Tag?.ToString(), "市场总览", StringComparison.Ordinal));
        DispatcherQueue.TryEnqueue(() => CatalogWorkspacePanel.StartBringIntoView());
    }

    /// <summary>
    /// Builds three identity-bound research entry points. The tiles deliberately
    /// contain only catalog identity and category metadata; they cannot imply a
    /// current quote, valuation score, historical conclusion, or recommendation.
    /// </summary>
    private void UpdateDashboardFeaturedEntries(IReadOnlyList<LocalCatalogEntry> entries)
    {
        ConfigureDashboardFeaturedEntry(DashboardFeaturedIndexOne, entries, "000300", "沪深300");
        ConfigureDashboardFeaturedEntry(DashboardFeaturedIndexTwo, entries, "000905", "中证500");
        ConfigureDashboardFeaturedEntry(DashboardFeaturedIndexThree, entries, "000922", "中证红利");
        DashboardFeaturedStatus.Text = _historicalPriceSnapshot.IsVerified
            ? "基础历史 · 待审计"
            : "历史记录待校验";
    }

    private void ConfigureDashboardFeaturedEntry(Button button, IReadOnlyList<LocalCatalogEntry> entries, string canonicalId, string fallbackName)
    {
        var entry = entries.FirstOrDefault(candidate => string.Equals(candidate.CanonicalId, canonicalId, StringComparison.Ordinal));
        var title = entry?.DisplayName ?? fallbackName;
        var identity = entry?.CanonicalId ?? canonicalId;
        var category = entry?.Category ?? "身份待校验";
        button.Tag = entry?.CanonicalId;
        button.Content = CreateFeaturedIndexTileContent(title, identity, category);
        button.IsEnabled = entry is not null;
        AutomationProperties.SetName(button, $"{title}，{category}，进入指数研究");
        ToolTipService.SetToolTip(button, $"{identity} · {category}");
    }

    private static StackPanel CreateFeaturedIndexTileContent(string title, string identity, string category)
    {
        var content = new StackPanel { Spacing = 3 };
        content.Children.Add(new TextBlock
        {
            Text = title,
            FontSize = 17,
            FontWeight = Microsoft.UI.Text.FontWeights.SemiBold,
            Foreground = new SolidColorBrush(Windows.UI.Color.FromArgb(255, 241, 243, 245)),
            TextTrimming = TextTrimming.CharacterEllipsis,
        });
        content.Children.Add(new TextBlock
        {
            Text = $"{identity} · {category}",
            FontSize = 13,
            Foreground = new SolidColorBrush(Windows.UI.Color.FromArgb(255, 136, 146, 160)),
            TextTrimming = TextTrimming.CharacterEllipsis,
        });
        return content;
    }

    private void OpenFeaturedIndex_Click(object sender, RoutedEventArgs args)
    {
        if (sender is not Button { Tag: string canonicalId })
        {
            return;
        }

        var entry = _verifiedCatalogEntries.FirstOrDefault(candidate =>
            string.Equals(candidate.CanonicalId, canonicalId, StringComparison.Ordinal));
        if (entry is null)
        {
            return;
        }

        WorkspaceNavigation.SelectedItem = IndexResearchNavigationItem;
        ShowVerifiedEntry(entry);
    }

    /// <summary>`n    /// Makes the signed catalogue boundary explicit instead of letting an identity count
    /// imply that every asset class requested for the long-term terminal is already present.
    /// This is catalogue metadata only; it never opens a source, a price, or a valuation.
    /// </summary>
    private static string BuildCatalogueScopeStatus(LocalCatalogSnapshotResult result)
    {
        if (!result.IsVerifiedRestrictedCatalog)
        {
            return "目录完整性未通过；不判断资产类别覆盖，也不展示估值或市场数据。";
        }

        var registeredCategories = result.Entries
            .Select(VerifiedCatalogResearchTaxonomy.ResolveCategory)
            .ToHashSet(StringComparer.Ordinal);
        var missingCategories = TargetAssetClassCategories
            .Where(category => !registeredCategories.Contains(category))
            .ToArray();
        if (missingCategories.Length == 0)
        {
            return $"当前已验证目录包含 {result.Entries.Count:N0} 个身份；海外、商品和债券/现金均已登记。仍须逐身份完成来源、字段与历史门禁。";
        }

        return $"当前已验证目录包含 {result.Entries.Count:N0} 个身份；尚未登记：{string.Join("、", missingCategories)}。这些类别不会用国内指数或通用 PE/PB 代替，待身份、来源和专属模型合同补齐。";
    }

    private void MainPage_Unloaded(object sender, RoutedEventArgs args)
    {
        _startupLoad.Invalidate();
        if (_monitoringStatusRefreshTimer is not null)
        {
            _monitoringStatusRefreshTimer.Stop();
        }
    }

    /// <summary>
    /// Monitoring status may only name identities from the separately verified
    /// local catalogue. The permanently prohibited 930903 family is never an
    /// admissible status target, even if a future envelope is correctly signed.
    /// </summary>
    private static IReadOnlySet<string> BuildMonitoringStatusAllowedIds(LocalCatalogSnapshotResult catalogResult)
    {
        if (!catalogResult.IsVerifiedRestrictedCatalog)
        {
            return new HashSet<string>(StringComparer.Ordinal);
        }

        return catalogResult.Entries
            .Select(entry => entry.CanonicalId)
            .Where(id => !id.Contains("930903", StringComparison.Ordinal))
            .ToHashSet(StringComparer.Ordinal);
    }

    /// <summary>
    /// Re-reads only the DPAPI-authenticated monitoring envelope. The desktop never opens the
    /// runtime SQLite database, a credential store, or a data-source connection to refresh this view.
    /// </summary>
    private void RefreshMonitoringStatusButton_Click(object sender, RoutedEventArgs args)
    {
        RefreshMonitoringStatus(isManualRefresh: true);
    }

    /// <summary>
    /// Re-reads the small DPAPI/HMAC-authenticated monitoring envelopes. A user-initiated
    /// refresh, or a changed history trust anchor, reloads bounded retained-history projections so the
    /// desktop can reflect a local history export without restarting. Neither path opens SQLite,
    /// a source response, a credential store, or a provider connection.
    /// </summary>
    private void RefreshMonitoringStatus(bool isManualRefresh)
    {
        if (_startupLoad.IsLoading) return;
        // This small reader rechecks expiry as well as bytes, including revocation.
        var catalog = _localCatalogSnapshotReader.ReadConfiguredSnapshot();
        var currentEntries = catalog.IsVerifiedRestrictedCatalog ? catalog.Entries : [];
        if (!currentEntries.SequenceEqual(_baseCatalogEntries))
        {
            // Recover through the complete existing reader/initialization path,
            // never by assigning allowlisted IDs from an unchecked file.
            MainPage_Loaded(this, new RoutedEventArgs());
            return;
        }
        _catalogSnapshot = catalog;
        UpdateCatalogRecoveryState();
        if (!catalog.IsVerifiedRestrictedCatalog) return;
        var monitoringResult = _monitoringStatusAllowedIds.Count > 0
            ? _localMonitoringStatusSnapshotReader.ReadConfiguredSnapshot(_monitoringStatusAllowedIds)
            : LocalMonitoringStatusSnapshotResult.Unavailable();
        _monitoringStatusSnapshot = monitoringResult;
        _monitoringMarketSnapshot = _monitoringStatusAllowedIds.Count > 0
            ? _localMonitoringMarketSnapshotReader.ReadConfiguredSnapshot(_monitoringStatusAllowedIds)
            : LocalMonitoringMarketSnapshotResult.Unavailable();
        RefreshMetricCoverageSnapshot(_monitoringStatusAllowedIds);
        RefreshRetainedMetricObservationSnapshot(_monitoringStatusAllowedIds);
        RefreshRuntimeMetricObservationSnapshot(_monitoringStatusAllowedIds);
        _retainedMetricAuditSnapshot = _localRetainedMetricAuditReader.ReadConfiguredSnapshot(_monitoringStatusAllowedIds);
        _researchEvidenceSnapshot = _localResearchEvidenceSnapshotReader.ReadConfiguredSnapshot(_monitoringStatusAllowedIds);
        var monitoringAuditResult = _localMonitoringAuditReader.ReadConfiguredAudit();
        _monitoringAuditResult = monitoringAuditResult;
        var monitoringAuditCheckpoint = _localMonitoringAuditCheckpointReader.ReadConfiguredCheckpoint();
        if (isManualRefresh || RetainedHistorySnapshotVersion.ReadConfigured() != _retainedHistoryVersion)
        {
            RefreshRetainedHistorySnapshots();
        }
        UpdateMetricCoverageStatus();
        UpdateResearchEvidenceStatus();
        BacktestReadinessStatus.Text = BuildBacktestReadinessStatus(_verifiedCatalogEntries);
        ApplyMonitoringStatusResult(monitoringResult);
        RefreshSelectedIndexEvidence(backgroundRefresh: !isManualRefresh);
        UpdateReportsPanel();
        DataCenterMonitoringAuditStatus.Text = MonitoringAuditDisplay.ResolveStatusText(monitoringAuditResult, monitoringAuditCheckpoint, MonitoringAuditDisplay.ResolveLatestTargetTradeDate(monitoringResult));
        if (isManualRefresh)
        {
            RefreshMonitoringStatusButton.Content = monitoringResult.IsVerified ? "状态已刷新" : "状态不可用";
        }
    }

    /// <summary>
    /// Reloads only bounded desktop projections produced from the retained local database by the
    /// offline exporter. The native UI never opens that database itself, and a malformed or
    /// unavailable projection remains restricted rather than falling back to an unverified value.
    /// </summary>
    private void RefreshRetainedHistorySnapshots()
    {
        var versionBeforeRead = RetainedHistorySnapshotVersion.ReadConfigured();
        var catalogHistorySnapshot = _monitoringStatusAllowedIds.Count > 0
            ? _localCatalogHistoricalPriceSnapshotReader.ReadConfiguredSnapshot(_monitoringStatusAllowedIds)
            : LocalHistoricalPriceSnapshot.Restricted();
        _historicalPriceSnapshot = catalogHistorySnapshot.IsVerified
            ? catalogHistorySnapshot
            : _localHistoricalPriceSnapshotReader.ReadConfiguredSnapshot();
        _historicalCoverageSnapshot = _localHistoricalCoverageSnapshotReader.ReadConfiguredSnapshot();
        // A publication racing these reads must be retried on the next tick.
        _retainedHistoryVersion = catalogHistorySnapshot.IsVerified
            && _historicalCoverageSnapshot.IsVerified
            && versionBeforeRead != "unavailable"
            && versionBeforeRead == RetainedHistorySnapshotVersion.ReadConfigured()
            ? versionBeforeRead : null;
        RefreshHistoryCoveragePresentation();
    }

    private void RefreshHistoryCoveragePresentation()
    {
        DataCenterFirstFiveHistoryStatus.Text = _historicalPriceSnapshot.IsVerified
            ? $"{_historicalPriceSnapshot.Series.Count} 条序列 / {_historicalPriceSnapshot.Series.Values.Sum(series => series.RetainedPointCount):N0} 个已保留交易日点位 / 历史保留截至 {FormatDate(_historicalPriceSnapshot.Series.Values.Max(series => series.EndDate))}"
            : "历史点位完整性未通过";
        DataCenterHistoryCoverageStatus.Text = _historicalCoverageSnapshot.IsVerified
            ? $"{_historicalCoverageSnapshot.Entries.Count:N0} 个身份 / {_historicalCoverageSnapshot.Entries.Values.Sum(entry => entry.PointCount):N0} 个已保留点位 / 历史保留截至 {FormatDate(_historicalCoverageSnapshot.Entries.Values.Max(entry => entry.EndDate))}"
            : "历史覆盖完整性未通过";
        DashboardHistoryValue.Text = _historicalCoverageSnapshot.IsVerified
            ? _historicalCoverageSnapshot.Entries.Count.ToString("N0")
            : _historicalPriceSnapshot.IsVerified ? _historicalPriceSnapshot.Series.Count.ToString("N0") : "—";
        DashboardHistoryStatus.Text = _historicalCoverageSnapshot.IsVerified
            ? $"个身份 · {_historicalCoverageSnapshot.Entries.Values.Sum(item => item.PointCount):N0} 条保留历史 · 截至 {FormatDate(_historicalCoverageSnapshot.Entries.Values.Max(item => item.EndDate))}"
            : _historicalPriceSnapshot.IsVerified
                ? $"条序列 · {_historicalPriceSnapshot.Series.Values.Sum(series => series.RetainedPointCount):N0} 条保留历史 · 截至 {FormatDate(_historicalPriceSnapshot.Series.Values.Max(series => series.EndDate))}"
                : "历史记录完整性未通过";
    }

    /// <summary>
    /// Applies only the signed coverage projection. It intentionally cannot show
    /// product names, fees, weights, raw constituent rows or recommendation text.
    /// </summary>
    private void UpdateResearchEvidenceStatus()
    {
        DataCenterProductMappingStatus.Text = _researchEvidenceSnapshot.IsVerified
            ? $"{_researchEvidenceSnapshot.ProductMappings.Count:N0} / {_verifiedCatalogEntries.Count:N0} 个身份具备已核验代表产品映射"
            : _researchEvidenceSnapshot.StatusText;
        DataCenterConstituentStatus.Text = _researchEvidenceSnapshot.IsVerified
            ? $"{_researchEvidenceSnapshot.Constituents.Count:N0} / {_verifiedCatalogEntries.Count:N0} 个身份具备已核验成分透视资料"
            : _researchEvidenceSnapshot.StatusText;
        DataCenterCandidateResearchStatus.Text = _candidateCollectionStatus.StatusText;
    }

    private async void ValidateResearchEvidenceButton_Click(object sender, RoutedEventArgs args) =>
        await RunResearchEvidenceImportAsync(apply: false);

    private async void ApplyResearchEvidenceButton_Click(object sender, RoutedEventArgs args) =>
        await RunResearchEvidenceImportAsync(apply: true);

    private async void RefreshResearchEvidenceSnapshotButton_Click(object sender, RoutedEventArgs args) =>
        await RunResearchEvidenceSnapshotRefreshAsync();

    /// <summary>
    /// Runs only the reviewed local importer with a filename constrained to its
    /// inbox. Standard error and raw importer details intentionally never enter
    /// the visual tree; the desktop shows only a fixed success/restricted state.
    /// </summary>
    private async Task RunResearchEvidenceImportAsync(bool apply)
    {
        if (!LocalResearchEvidenceImportGateway.TryCreateCommand(ResearchEvidenceFileInput.Text, apply, out var command)
            || !File.Exists(LocalResearchEvidenceImportGateway.PythonPath)
            || !File.Exists(LocalResearchEvidenceImportGateway.ImporterPath))
        {
            ResearchEvidenceImportStatus.Text = "证据包未预检：请仅填写本机受控收件箱中的 JSON 文件名，并确认本地运行时可用。";
            return;
        }

        ValidateResearchEvidenceButton.IsEnabled = false;
        ApplyResearchEvidenceButton.IsEnabled = false;
        RefreshResearchEvidenceSnapshotButton.IsEnabled = false;
        try
        {
            var start = new ProcessStartInfo
            {
                FileName = LocalResearchEvidenceImportGateway.PythonPath,
                UseShellExecute = false,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                CreateNoWindow = true,
                WorkingDirectory = LocalResearchEvidenceImportGateway.InboxDirectory,
            };
            start.ArgumentList.Add("-E");
            start.ArgumentList.Add("-B");
            start.ArgumentList.Add(LocalResearchEvidenceImportGateway.ImporterPath);
            start.ArgumentList.Add("--evidence-file");
            start.ArgumentList.Add(command.EvidencePath);
            if (command.Apply)
            {
                start.ArgumentList.Add("--apply");
                start.ArgumentList.Add("--acknowledge-local-evidence-only");
            }
            foreach (var name in new[] { "TUSHARE_TOKEN", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy" })
            {
                start.Environment.Remove(name);
            }
            start.Environment["NO_PROXY"] = "*";
            start.Environment["PYTHONNOUSERSITE"] = "1";
            start.Environment["PYTHONDONTWRITEBYTECODE"] = "1";

            using var process = Process.Start(start);
            if (process is null)
            {
                ResearchEvidenceImportStatus.Text = "本地证据包未执行：运行器不可用。";
                return;
            }
            var outputTask = process.StandardOutput.ReadToEndAsync();
            _ = process.StandardError.ReadToEndAsync();
            await process.WaitForExitAsync();
            var result = LocalResearchEvidenceImportGateway.ParseResult(await outputTask, command.Apply);
            if (process.ExitCode != 0 || !result.IsAccepted)
            {
                ResearchEvidenceImportStatus.Text = "证据包未通过本机完整性校验，未展示或写入任何资料。";
                return;
            }

            if (!command.Apply)
            {
                ResearchEvidenceImportStatus.Text = $"预检通过：产品记录 {result.ProductCount:N0} 条，成分记录 {result.ConstituentCount:N0} 条。尚未写入本地数据库。";
                return;
            }

            ResearchEvidenceImportStatus.Text = result.SnapshotPublished
                ? $"本地证据已追加：产品记录 {result.ProductCount:N0} 条，成分记录 {result.ConstituentCount:N0} 条；桌面状态将在本次刷新后更新。正式估值仍关闭。"
                : $"本地证据已追加：产品记录 {result.ProductCount:N0} 条，成分记录 {result.ConstituentCount:N0} 条；桌面投影待下次本机刷新。正式估值仍关闭。";
            RefreshResearchEvidenceProjection();
        }
        catch (InvalidOperationException)
        {
            ResearchEvidenceImportStatus.Text = "本地证据包未执行：运行器状态不可用。";
        }
        catch (System.ComponentModel.Win32Exception)
        {
            ResearchEvidenceImportStatus.Text = "本地证据包未执行：运行器不可用。";
        }
        finally
        {
            ValidateResearchEvidenceButton.IsEnabled = true;
            ApplyResearchEvidenceButton.IsEnabled = true;
            RefreshResearchEvidenceSnapshotButton.IsEnabled = true;
        }
    }

    /// <summary>
    /// Restores only the bounded desktop projection after a previously
    /// committed evidence import. It has no filename, no source artifact, no
    /// database write path in the desktop, and no formal-valuation capability.
    /// </summary>
    private async Task RunResearchEvidenceSnapshotRefreshAsync()
    {
        if (!File.Exists(LocalResearchEvidenceImportGateway.PythonPath)
            || !File.Exists(LocalResearchEvidenceImportGateway.SnapshotRefresherPath))
        {
            ResearchEvidenceImportStatus.Text = "资料摘要未重建：本机恢复工具不可用。";
            return;
        }

        ValidateResearchEvidenceButton.IsEnabled = false;
        ApplyResearchEvidenceButton.IsEnabled = false;
        RefreshResearchEvidenceSnapshotButton.IsEnabled = false;
        try
        {
            var start = new ProcessStartInfo
            {
                FileName = LocalResearchEvidenceImportGateway.PythonPath,
                UseShellExecute = false,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                CreateNoWindow = true,
                WorkingDirectory = LocalResearchEvidenceImportGateway.InboxDirectory,
            };
            start.ArgumentList.Add("-E");
            start.ArgumentList.Add("-B");
            start.ArgumentList.Add(LocalResearchEvidenceImportGateway.SnapshotRefresherPath);
            start.ArgumentList.Add("--acknowledge-local-projection-only");
            foreach (var name in new[] { "TUSHARE_TOKEN", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy" })
            {
                start.Environment.Remove(name);
            }
            start.Environment["NO_PROXY"] = "*";
            start.Environment["PYTHONNOUSERSITE"] = "1";
            start.Environment["PYTHONDONTWRITEBYTECODE"] = "1";

            using var process = Process.Start(start);
            if (process is null)
            {
                ResearchEvidenceImportStatus.Text = "资料摘要未重建：本机恢复工具不可用。";
                return;
            }
            var outputTask = process.StandardOutput.ReadToEndAsync();
            _ = process.StandardError.ReadToEndAsync();
            await process.WaitForExitAsync();
            if (process.ExitCode != 0 || !LocalResearchEvidenceImportGateway.IsAcceptedSnapshotRefreshResult(await outputTask))
            {
                ResearchEvidenceImportStatus.Text = "资料摘要未重建：现有本地资料尚未通过完整性校验。未改变既有证据，正式估值保持关闭。";
                return;
            }

            ResearchEvidenceImportStatus.Text = "本地资料摘要已重建并通过受信投影校验；未重复导入资料，正式估值保持关闭。";
            RefreshResearchEvidenceProjection();
        }
        catch (InvalidOperationException)
        {
            ResearchEvidenceImportStatus.Text = "资料摘要未重建：本机恢复工具状态不可用。";
        }
        catch (System.ComponentModel.Win32Exception)
        {
            ResearchEvidenceImportStatus.Text = "资料摘要未重建：本机恢复工具不可用。";
        }
        finally
        {
            ValidateResearchEvidenceButton.IsEnabled = true;
            ApplyResearchEvidenceButton.IsEnabled = true;
            RefreshResearchEvidenceSnapshotButton.IsEnabled = true;
        }
    }

    private void RefreshResearchEvidenceProjection()
    {
        _researchEvidenceSnapshot = _monitoringStatusAllowedIds.Count > 0
            ? _localResearchEvidenceSnapshotReader.ReadConfiguredSnapshot(_monitoringStatusAllowedIds)
            : LocalResearchEvidenceSnapshot.Unavailable();
        _candidateCollectionStatus = _localCandidateCollectionStatusReader.ReadConfiguredStatus();
        UpdateResearchEvidenceStatus();
        UpdateReportsPanel();
        if (!string.IsNullOrWhiteSpace(_selectedCanonicalId)
            && _verifiedCatalogEntries.FirstOrDefault(entry => string.Equals(entry.CanonicalId, _selectedCanonicalId, StringComparison.Ordinal)) is { } selected)
        {
            if (NativeIdentityRestriction.IsRestricted(selected.CanonicalId))
            {
                ShowIdentityRestrictedEntry(selected);
                return;
            }
            SelectedIndexProductStatus.Text = BuildProductMappingText(selected.CanonicalId);
            SelectedIndexConstituentStatus.Text = BuildConstituentText(selected.CanonicalId);
            var category = VerifiedCatalogResearchTaxonomy.ResolveCategory(selected);
            UpdateLocalResearchBrief(selected, IndexResearchProfileCatalog.For(selected.CanonicalId, category), CreateAutomaticAssessmentPlan(selected, category));
        }
    }

    /// <summary>
    /// Refreshes the value-free, DPAPI/HMAC-authenticated metric coverage projection.  The
    /// runtime projection is preferred once present; an absent projection can safely fall back
    /// to the packaged audit snapshot, while an invalid present projection remains restricted.
    /// This method never opens SQLite, a receipt, a credential store, or a provider connection.
    /// </summary>
    private void RefreshMetricCoverageSnapshot(IReadOnlySet<string> permittedIds)
    {
        var runtimeMetricCoverage = permittedIds.Count > 0
            ? _localRuntimeMetricCoverageSnapshotReader.ReadConfiguredSnapshot(permittedIds)
            : LocalRuntimeMetricCoverageReadResult.Unavailable();
        _metricCoverageSnapshot = runtimeMetricCoverage.State == LocalRuntimeMetricCoverageState.Unavailable
            ? _localMetricCoverageSnapshotReader.ReadConfiguredSnapshot()
            : runtimeMetricCoverage.Snapshot;
    }

    private void RefreshRetainedMetricObservationSnapshot(IReadOnlySet<string> permittedIds)
    {
        _retainedMetricObservationSnapshot = permittedIds.Count > 0
            ? _localRetainedMetricObservationSnapshotReader.ReadConfiguredSnapshot(permittedIds)
            : LocalRetainedMetricObservationSnapshotResult.Unavailable();
    }
    /// <summary>
    /// Re-reads only the bounded DPAPI/HMAC-authenticated monitoring-metric envelope.
    /// The desktop does not open runtime SQLite and a malformed envelope cannot fall
    /// back to retained history or enable formal valuation.
    /// </summary>
    private void RefreshRuntimeMetricObservationSnapshot(IReadOnlySet<string> permittedIds)
    {
        _runtimeMetricObservationSnapshot = permittedIds.Count > 0
            ? _localRuntimeMetricObservationSnapshotReader.ReadConfiguredSnapshot(permittedIds)
            : LocalRuntimeMetricObservationSnapshotResult.Unavailable();
    }

    /// <summary>
    /// Keeps the dashboard and data-centre coverage labels coherent after a local signed snapshot
    /// refresh.  It intentionally reports coverage only, never metric values or a valuation score.
    /// </summary>
    private void UpdateMetricCoverageStatus()
    {
        var auditText = _retainedMetricAuditSnapshot.IsVerified
            ? $"；字段审计：{_retainedMetricAuditSnapshot.EntriesByCanonicalId.Values.Sum(items => items.Count):N0} 项均受限"
            : "；字段审计：完整性未通过";
        var sourceAdmissionText = _metricSourceAdmission.StatusText;
        var runtimeMonitoringText = MonitoringMetricPresentation.BuildCoverageStatus(_runtimeMetricObservationSnapshot);
        DataCenterMetricCoverageStatus.Text = _metricCoverageSnapshot.IsVerified
            ? $"{runtimeMonitoringText}；保留基础指标：{_metricCoverageSnapshot.Entries.Count:N0} 个身份 / {_metricCoverageSnapshot.Entries.Values.Sum(entry => entry.RecordCount):N0} 条记录（待审计）{auditText}；{sourceAdmissionText}"
            : $"{runtimeMonitoringText}；保留基础指标覆盖完整性未通过；{sourceAdmissionText}";
        DashboardMetricValue.Text = _metricCoverageSnapshot.IsVerified
            ? _metricCoverageSnapshot.Entries.Count.ToString("N0")
            : "—";
        DashboardMetricsStatus.Text = _metricCoverageSnapshot.IsVerified
            ? $"个身份 · {_metricCoverageSnapshot.Entries.Values.Sum(item => item.RecordCount):N0} 条保留指标 · 待口径审计"
            : "基础指标完整性未通过";
    }

    /// <summary>
    /// Refreshes the evidence-only detail lines for the current selection after a background
    /// envelope refresh.  It does not navigate, scroll, start an update, or create a valuation;
    /// all values remain outside the desktop projection until their independent gates close.
    /// </summary>
    private void RefreshSelectedIndexEvidence(bool backgroundRefresh = false)
    {
        if (string.IsNullOrWhiteSpace(_selectedCanonicalId))
        {
            return;
        }

        var selected = _verifiedCatalogEntries.FirstOrDefault(entry =>
            string.Equals(entry.CanonicalId, _selectedCanonicalId, StringComparison.Ordinal));
        if (selected is null)
        {
            return;
        }

        if (NativeIdentityRestriction.IsRestricted(selected.CanonicalId))
        {
            ShowIdentityRestrictedEntry(selected);
            return;
        }

        var category = VerifiedCatalogResearchTaxonomy.ResolveCategory(selected);
        var profile = IndexResearchProfileCatalog.For(selected.CanonicalId, category);
        var assessmentPlan = CreateAutomaticAssessmentPlan(selected, category, profile);
        UpdateHistoricalPoints(selected.CanonicalId, backgroundRefresh: backgroundRefresh);
        SelectedIndexMetricCoverageStatus.Text = BuildSelectedIndexMetricStatus(selected.CanonicalId);
        SelectedIndexProductStatus.Text = BuildProductMappingText(selected.CanonicalId);
        SelectedIndexConstituentStatus.Text = BuildConstituentText(selected.CanonicalId);
        UpdateLocalResearchBrief(selected, profile, assessmentPlan);
    }

    private string BuildMetricCoverageDetailText(string canonicalId)
    {
        var coverageText = _metricCoverageSnapshot.IsVerified
            && _metricCoverageSnapshot.Entries.TryGetValue(canonicalId, out var metricCoverage)
                ? $"基础指标覆盖：{string.Join("、", metricCoverage.FieldNames)} · {metricCoverage.StartDate[..4]}-{metricCoverage.StartDate[4..6]}-{metricCoverage.StartDate[6..]} 至 {metricCoverage.EndDate[..4]}-{metricCoverage.EndDate[4..6]}-{metricCoverage.EndDate[6..]} · {metricCoverage.RecordCount:N0} 条记录（数值未展示，待审计）"
                : "基础指标覆盖：尚无可验证本地记录；不展示估值指标或评分";
        var admissionText = _metricSourceAdmission.IsCandidate(canonicalId)
            ? "基础指标来源：候选已登记；当前自动写入与正式估值未开放"
            : _metricSourceAdmission.IsVerified
                ? "基础指标来源：该身份尚未登记适配来源"
                : "基础指标来源：候选合同完整性未通过";
        return $"{coverageText}；{admissionText}";
    }

    /// <summary>
    /// Keeps the default index workspace focused on one useful fact: either a
    /// receipt-bound current monitoring value, or a compact, value-free history
    /// coverage summary. Audit detail remains in the dedicated valuation tab;
    /// it must not turn the overview into a status wall.
    /// </summary>
    private string BuildSelectedIndexMetricStatus(string canonicalId)
    {
        var currentMetricText = MonitoringMetricPresentation.BuildCompact(_runtimeMetricObservationSnapshot, canonicalId);
        if (!string.IsNullOrWhiteSpace(currentMetricText))
        {
            return $"{currentMetricText} · 监测数据";
        }

        if (_metricCoverageSnapshot.IsVerified
            && _metricCoverageSnapshot.Entries.TryGetValue(canonicalId, out var metricCoverage))
        {
            var endDate = $"{metricCoverage.EndDate[..4]}-{metricCoverage.EndDate[4..6]}-{metricCoverage.EndDate[6..]}";
            return $"{string.Join(" / ", metricCoverage.FieldNames)} · {metricCoverage.RecordCount:N0} 条 · 至 {endDate}";
        }

        return "暂无已核验基础指标";
    }

    private void StartMonitoringStatusRefreshTimer()
    {
        _monitoringStatusRefreshTimer ??= new DispatcherTimer
        {
            Interval = TimeSpan.FromMinutes(2),
        };
        _monitoringStatusRefreshTimer.Tick -= MonitoringStatusRefreshTimer_Tick;
        _monitoringStatusRefreshTimer.Tick += MonitoringStatusRefreshTimer_Tick;
        _monitoringStatusRefreshTimer.Start();
    }

    private void MonitoringStatusRefreshTimer_Tick(object? sender, object args)
    {
        RefreshMonitoringStatus(isManualRefresh: false);
    }

    private void ApplyMonitoringStatusResult(LocalMonitoringStatusSnapshotResult monitoringResult)
    {
        RuntimeStatusTitle.Text = monitoringResult.IsVerified ? "本机监测状态已校验" : "受限运行：本机监测状态不可用";
        RuntimeStatusDetail.Text = monitoringResult.StatusText;
        RuntimeStatusUpdatedAt.Text = $"{monitoringResult.StatusUpdatedAtText} · 本窗口每 2 分钟自动核验本机状态";
        RuntimeStatusTag.Text = monitoringResult.IsVerified ? "本机监测" : "受限模式";
        DashboardMonitoringValue.Text = monitoringResult.IsVerified
            ? monitoringResult.Entries.Count.ToString("N0")
            : "—";
        DashboardStatusUpdated.Text = monitoringResult.IsVerified
            ? monitoringResult.StatusUpdatedAtText
            : "状态更新时间：待校验";
        MonitoringTaskStatus.Text = BuildMonitoringTaskSummary(monitoringResult);
        var gatedRollout = MonitoringRolloutGate.Resolve(monitoringResult.SafeRollout, _monitoringAuditResult, MonitoringAuditDisplay.ResolveLatestTargetTradeDate(monitoringResult));
        DashboardRolloutStatus.Text = gatedRollout.StatusText;
        DashboardRolloutDetail.Text = gatedRollout.DetailText;
        DataCenterMonitoringStatus.Text = monitoringResult.IsVerified
            ? $"{monitoringResult.Entries.Count:N0} 条本机监测状态已校验 / {(_monitoringMarketSnapshot.IsVerified ? _monitoringMarketSnapshot.Entries.Count : 0):N0} 条点位已核验"
            : "监测状态未通过完整性校验";
        DataCenterRolloutStatus.Text = gatedRollout.StatusText;
        DataCenterRolloutDetail.Text = gatedRollout.DetailText;

        if (_baseCatalogEntries.Count == 0)
        {
            return;
        }

        _verifiedCatalogEntries = ApplyMonitoringStatus(_baseCatalogEntries, monitoringResult)
            .Select(NativeIdentityRestriction.Present).ToArray();
        UpdateDashboardDataCompletionSummary();
        RefreshScreenshotIndexResearchRequests();
        ApplyCatalogCategoryFilter();
        RefreshDataCenterAssessmentRows();
        RefreshDataCompletionRows();
        RefreshAssessmentModelFactoryRows();
        RefreshWatchlistPanel();
        RefreshDataCenterMonitoringRows(monitoringResult);
        if (!string.IsNullOrWhiteSpace(_selectedCanonicalId))
        {
            var selected = _verifiedCatalogEntries.FirstOrDefault(entry =>
                string.Equals(entry.CanonicalId, _selectedCanonicalId, StringComparison.Ordinal));
            if (selected is not null)
            {
                var category = VerifiedCatalogResearchTaxonomy.ResolveCategory(selected);
                var profile = IndexResearchProfileCatalog.For(selected.CanonicalId, category);
                SelectedIndexMonitoringStatus.Text = selected.MonitoringText;
                SelectedIndexMonitoringStage.Text = selected.MonitoringText;
                // The two-minute refresh re-reads only DPAPI/HMAC-protected local envelopes.
                // Keep the already-open research detail in sync with a newly completed
                // monitoring cycle, but expose a point only through the same receipt-bound
                // projection used when the user initially opened the index.
                UpdateSelectedIndexMarketQuote(selected.CanonicalId);
                UpdateLocalResearchBrief(selected, profile, CreateAutomaticAssessmentPlan(selected, category, profile));
            }
        }
    }

    /// <summary>
    /// Keeps the home workspace honest about rollout progress.  The reader has
    /// already mapped every signed state to a fixed Chinese enum; this method
    /// aggregates only those enums and never surfaces a provider or database
    /// field.  A verified envelope is therefore not misread as every route
    /// having received a current-day update.
    /// </summary>
    private static string BuildMonitoringTaskSummary(LocalMonitoringStatusSnapshotResult monitoringResult)
    {
        if (!monitoringResult.IsVerified)
        {
            return "更新状态：受限";
        }

        var groups = new[]
        {
            (Label: "已更新", MonitoringText: "已更新（监测）"),
            (Label: "延迟", MonitoringText: "更新延迟"),
            (Label: "异常", MonitoringText: "数据异常"),
            (Label: "受限", MonitoringText: "受限"),
            (Label: "等待校验", MonitoringText: "等待校验"),
        }
        .Select(group => new
        {
            group.Label,
            Count = monitoringResult.Entries.Values.Count(status =>
                string.Equals(status.MonitoringText, group.MonitoringText, StringComparison.Ordinal)),
        })
        .Where(group => group.Count > 0)
        .Select(group => $"{group.Label} {group.Count:N0}");

        return $"更新状态：{string.Join("｜", groups)}";
    }

    /// <summary>
    /// Projects only authenticated monitoring-state entries into the data center.
    /// It deliberately joins them to the already trusted identity catalog and never opens SQLite,
    /// a receipt, a source response, a credential store, or a market/valuation record.
    /// </summary>
    private void RefreshDataCenterMonitoringRows(LocalMonitoringStatusSnapshotResult monitoringResult)
    {
        if (!monitoringResult.IsVerified || _verifiedCatalogEntries.Count == 0)
        {
            DataCenterMonitoringList.ItemsSource = null;
            DataCenterMonitoringList.Visibility = Visibility.Collapsed;
            DataCenterMonitoringRowsNotice.Text = "已授权监测目录的本机状态未通过完整性校验，因此不显示逐条结果。";
            return;
        }

        var monitoredEntries = monitoringResult.Entries.Keys
            .Select(canonicalId => _verifiedCatalogEntries.FirstOrDefault(entry =>
                string.Equals(entry.CanonicalId, canonicalId, StringComparison.Ordinal)))
            .Where(entry => entry is not null)
            .Cast<LocalCatalogEntry>()
            .OrderBy(entry => entry.DisplayName, StringComparer.CurrentCulture)
            .Select(ToCatalogBrowseRow)
            .ToArray();

        DataCenterMonitoringList.ItemsSource = monitoredEntries;
        DataCenterMonitoringList.Visibility = monitoredEntries.Length == 0 ? Visibility.Collapsed : Visibility.Visible;
        if (monitoredEntries.Length == 0)
        {
            DataCenterMonitoringRowsNotice.Text = "签名状态中没有可与本地受信目录对应的指数，因此不显示逐条结果。";
            return;
        }

        // MonitoringText originates exclusively from LocalMonitoringStatusSnapshotReader's
        // fixed Chinese enum map.  Show the complete directory's real state breakdown so
        // a waiting route is never mistaken for missing catalogue coverage or a completed
        // daily update.
        var states = new[] { "已更新（监测）", "更新延迟", "数据异常", "受限", "等待校验" }
            .Select(state => new { State = state, Count = monitoredEntries.Count(entry => string.Equals(entry.MonitoringText, state, StringComparison.Ordinal)) })
            .Where(item => item.Count > 0)
            .Select(item => $"{item.State} {item.Count:N0} 条");
        DataCenterMonitoringRowsNotice.Text =
            $"已校验 {monitoredEntries.Length:N0} 条本机监测状态（{string.Join("、", states)}）；数据日期仅表示监测目标日，不代表正式估值。";
    }

    /// <summary>
    /// Builds a compact, value-free model-routing table for every verified identity.
    /// Each row remains bound to the index-specific planner; a shared PE/PB fallback
    /// is never created for an unknown, prohibited, commodity, fixed-income, or factor route.
    /// </summary>
    private void RefreshDataCenterAssessmentRows()
    {
        if (_verifiedCatalogEntries.Count == 0)
        {
            DataCenterAssessmentList.ItemsSource = null;
            DataCenterAssessmentList.Visibility = Visibility.Collapsed;
            DataCenterAssessmentRowsNotice.Text = "本地目录未通过完整性校验，因此不显示自动评估路由。";
            return;
        }

        var rows = _verifiedCatalogEntries
            .Select(ToAutomaticAssessmentBrowseRow)
            .OrderBy(row => row.ResearchCategory, StringComparer.CurrentCulture)
            .ThenBy(row => row.Entry.DisplayName, StringComparer.CurrentCulture)
            .ToArray();
        DataCenterAssessmentList.ItemsSource = rows;
        DataCenterAssessmentList.Visibility = Visibility.Visible;
        DataCenterAssessmentRowsNotice.Text = $"已登记 {rows.Count(row => !row.ModelText.StartsWith("身份禁配", StringComparison.Ordinal) && !row.ModelText.StartsWith("待模型登记", StringComparison.Ordinal)):N0}/{rows.Length:N0} 条自动评估路由；仅显示模型和门禁，正式估值仍关闭。";
    }

    private AutomaticAssessmentBrowseRow ToAutomaticAssessmentBrowseRow(LocalCatalogEntry entry)
    {
        var category = VerifiedCatalogResearchTaxonomy.ResolveCategory(entry);
        var profile = IndexResearchProfileCatalog.For(entry.CanonicalId, category);
        var plan = CreateAutomaticAssessmentPlan(entry, category, profile);
        var fieldGate = plan.HasRequiredMetricCoverage
            ? "字段：已核验"
            : plan.BlockingGates.FirstOrDefault(gate => gate.Contains("基础字段", StringComparison.Ordinal))
              ?? "字段：未满足专属模型要求";
        var verifiedHistoryPointCount = _historicalCoverageSnapshot.IsVerified
            && _historicalCoverageSnapshot.Entries.TryGetValue(entry.CanonicalId, out var coverage)
            ? coverage.PointCount
            : 0;
        var historyGate = plan.HasRequiredHistoricalCoverage
            ? $"历史：已核验 {verifiedHistoryPointCount:N0} 点 / 模型最低 {plan.MinimumHistoryPoints:N0} 点"
            : plan.BlockingGates.FirstOrDefault(gate => gate.StartsWith("历史", StringComparison.Ordinal))
              ?? "历史：未满足专属模型要求";
        return new AutomaticAssessmentBrowseRow(
            entry,
            category,
            plan.IsModelRegistered ? $"{plan.ModelFamily} · {plan.RoutingBasis}" : plan.ModelFamily,
            fieldGate,
            historyGate,
            plan.IsFormalEvaluationEligible ? "正式估值：已开放" : "正式估值：未开放");
    }

    /// <summary>
    /// Presents a concrete, value-free next action for every verified identity.
    /// This is an operational data-completion view, never a readiness shortcut:
    /// even a row with every visible coverage item still remains formal-disabled
    /// until source, PIT, definition continuity and independent gates close.
    /// </summary>
    private void RefreshDataCompletionRows()
    {
        if (DataCompletionList is null || DataCompletionRowsNotice is null || DataCompletionModelCoverageNotice is null)
        {
            return;
        }

        if (_verifiedCatalogEntries.Count == 0)
        {
            DataCompletionList.ItemsSource = null;
            DataCompletionList.Visibility = Visibility.Collapsed;
            DataCompletionRowsNotice.Text = "本地目录未通过完整性校验，因此不显示逐指数数据补齐项。";
            DataCompletionModelCoverageNotice.Text = "自动模型覆盖：目录完整性未通过，按受限状态处理。";
            return;
        }

        var allRows = _verifiedCatalogEntries
            .Select(ToDataCompletionBrowseRow)
            .OrderBy(row => row.WorkPriority)
            .ThenBy(row => row.Entry.DisplayName, StringComparer.CurrentCulture)
            .ToArray();
        var selectedItem = DataCompletionScopeFilter?.SelectedItem as ComboBoxItem;
        var scope = selectedItem?.Tag as string ?? "all";
        var scopeLabel = selectedItem?.Content as string ?? "全部缺口";
        var rows = DataCompletionPlanner.Filter(allRows, scope);
        DataCompletionList.ItemsSource = rows;
        DataCompletionList.Visibility = Visibility.Visible;
        var evidenceComplete = rows.Count(row => row.ResearchEvidenceText == "产品/成分：已核验");
        DataCompletionModelCoverageNotice.Text = DataCompletionPlanner.BuildModelCoverageSummary(allRows);
        DataCompletionRowsNotice.Text = $"{scopeLabel}：显示 {rows.Count:N0}/{allRows.Length:N0} 条身份；{DataCompletionPlanner.BuildMonitoringSummary(rows)}；产品和成分证据已同时核验 {evidenceComplete:N0} 条。所有正式估值仍关闭。";
    }

    private void DataCompletionScopeFilter_SelectionChanged(object sender, SelectionChangedEventArgs args) =>
        RefreshDataCompletionRows();

    /// <summary>
    /// Keeps the report workspace factual.  The native client summarizes only
    /// the already hash- or DPAPI-verified local projections; it neither opens
    /// SQLite nor infers missing coverage from a static marketing number.
    /// </summary>
    private void UpdateReportsPanel()
    {
        if (_verifiedCatalogEntries.Count == 0)
        {
            ReportCatalogFact.Text = "• 指数身份目录：本机完整性校验未通过，报告不引用目录内容。";
            ReportHistoryFact.Text = "• 基础历史：本机完整性校验未通过，不引用历史点位。";
            ReportMonitoringFact.Text = "• 收盘后监测：本机回执不可用，不报告更新结果。";
            ReportCompletionFact.Text = "• 产品、成分与字段证据：目录不可用，保持受限。";
            ReportFormalGate.Text = "研究结论暂不可用";
            ReportFormalGateDetail.Text = "目录完整性未通过；不会展示正式估值、评分、分位、回测或投资建议。";
            return;
        }

        var categoryCount = VerifiedCatalogSearch.SummarizeCategories(_verifiedCatalogEntries, []).Count;
        var catalogCategories = _verifiedCatalogEntries
            .Select(VerifiedCatalogResearchTaxonomy.ResolveCategory)
            .ToHashSet(StringComparer.Ordinal);
        var assetClassGaps = new List<string>();
        if (!catalogCategories.Contains("海外市场"))
        {
            assetClassGaps.Add("海外市场");
        }
        if (!catalogCategories.Contains("商品"))
        {
            assetClassGaps.Add("商品");
        }
        if (!catalogCategories.Contains("债券与现金"))
        {
            assetClassGaps.Add("债券/现金");
        }
        var assetScopeText = assetClassGaps.Count == 0
            ? "资产类别均已有受控身份目录"
            : $"尚未纳入经验证身份的：{string.Join("、", assetClassGaps)}";
        ReportCatalogFact.Text = $"• 指数身份目录：{_verifiedCatalogEntries.Count:N0} 个已验证身份，{categoryCount:N0} 个保守研究分类；{assetScopeText}；930903 永久受限。";

        ReportHistoryFact.Text = _historicalCoverageSnapshot.IsVerified
            ? $"• 基础历史：{_historicalCoverageSnapshot.Entries.Count:N0} 个身份、{_historicalCoverageSnapshot.Entries.Values.Sum(entry => entry.PointCount):N0} 个已保留点位；仍待来源与口径审计。"
            : "• 基础历史：完整性校验未通过，不引用历史点位。";

        ReportMonitoringFact.Text = _monitoringStatusSnapshot.IsVerified
            ? $"• 收盘后监测：{_monitoringStatusSnapshot.Entries.Count:N0} 条经本机回执校验的状态记录；正式估值仍独立门禁。"
            : "• 收盘后监测：本机回执尚不可用；不报告更新成功或失败结果。";

        var metricEvidenceCount = _metricCoverageSnapshot.IsVerified
            ? _metricCoverageSnapshot.Entries.Count
            : 0;
        var productEvidenceCount = _researchEvidenceSnapshot.IsVerified
            ? _researchEvidenceSnapshot.ProductMappings.Count
            : 0;
        var constituentEvidenceCount = _researchEvidenceSnapshot.IsVerified
            ? _researchEvidenceSnapshot.Constituents.Count
            : 0;
        ReportCompletionFact.Text = $"• 字段、产品与成分证据：字段覆盖 {metricEvidenceCount:N0} 条；产品映射 {productEvidenceCount:N0} 条；成分透视 {constituentEvidenceCount:N0} 条。未核验项目不作推荐或推测。";
        ReportFormalGate.Text = "研究结论暂不可用";
        ReportFormalGateDetail.Text = "正式估值、评分、历史分位、估值三线、回测与投资建议均须逐指数通过来源、字段、历史和模型门禁后才可出现。";
    }

    private DataCompletionBrowseRow ToDataCompletionBrowseRow(LocalCatalogEntry entry)
    {
        var category = VerifiedCatalogResearchTaxonomy.ResolveCategory(entry);
        var profile = IndexResearchProfileCatalog.For(entry.CanonicalId, category);
        var plan = CreateAutomaticAssessmentPlan(entry, category, profile);
        var productVerified = _researchEvidenceSnapshot.IsVerified
            && _researchEvidenceSnapshot.ProductMappings.ContainsKey(entry.CanonicalId);
        var constituentVerified = _researchEvidenceSnapshot.IsVerified
            && _researchEvidenceSnapshot.Constituents.ContainsKey(entry.CanonicalId);
        var historicalPointCount = _historicalCoverageSnapshot.IsVerified
            && _historicalCoverageSnapshot.Entries.TryGetValue(entry.CanonicalId, out var coverage)
            ? coverage.PointCount
            : 0;
        return DataCompletionPlanner.Create(
            entry,
            category,
            plan,
            productVerified,
            constituentVerified,
            historicalPointCount,
            _monitoringAuditResult,
            _metricSourceAdmission.IsVerified ? _metricSourceAdmission.CandidateCanonicalIds : null,
            MonitoringAuditDisplay.ResolveLatestTargetTradeDate(_monitoringStatusSnapshot));
    }

    private void DataCompletionList_ItemClick(object sender, ItemClickEventArgs args)
    {
        if (args.ClickedItem is not DataCompletionBrowseRow { Entry: var entry })
        {
            return;
        }

        WorkspaceNavigation.SelectedItem = IndexResearchNavigationItem;
        ShowVerifiedEntry(entry);
    }

    /// <summary>
    /// Shows the actual registered model families and their catalogue coverage.
    /// This is an audit view of routing and gates, never a substitute for a
    /// formal valuation result. A route still needs per-index source, field,
    /// PIT, history and independent acceptance evidence before calculation.
    /// </summary>
    private void RefreshAssessmentModelFactoryRows()
    {
        if (_verifiedCatalogEntries.Count == 0)
        {
            AssessmentModelFactoryList.ItemsSource = null;
            AssessmentModelFactoryList.Visibility = Visibility.Collapsed;
            AssessmentModelFactoryNotice.Text = "本地目录未通过完整性校验，因此不显示模型工厂覆盖范围。";
            return;
        }

        var rows = _verifiedCatalogEntries
            .Select(entry => CreateAutomaticAssessmentPlan(entry))
            .Where(plan => plan.IsModelRegistered)
            .GroupBy(plan => new
            {
                plan.ModelFamily,
                plan.AssessmentMethod,
                plan.Guardrail,
                RequiredMetrics = string.Join("、", plan.RequiredMetrics),
            })
            .OrderBy(group => group.Key.ModelFamily, StringComparer.CurrentCulture)
            .Select(group => new AssessmentModelFactoryRow(
                group.Key.ModelFamily,
                group.Count(),
                group.Key.RequiredMetrics,
                group.Key.AssessmentMethod,
                group.Key.Guardrail,
                "正式估值：未开放"))
            .ToArray();

        AssessmentModelFactoryList.ItemsSource = rows;
        AssessmentModelFactoryList.Visibility = Visibility.Visible;
        AssessmentModelFactoryNotice.Text = $"当前目录按 {rows.Length:N0} 类已启用模型路由 {rows.Sum(row => row.RoutedIdentityCount):N0} 个身份；本地模型登记册共 {AssessmentModelRegistry.ConfiguredModelCount:N0} 类，未命中当前目录的模型保留待后续指数接入。所有正式估值门禁仍关闭。";
    }

    private void DataCenterAssessmentList_ItemClick(object sender, ItemClickEventArgs args)
    {
        if (args.ClickedItem is not AutomaticAssessmentBrowseRow { Entry: var entry })
        {
            return;
        }

        WorkspaceNavigation.SelectedItem = IndexResearchNavigationItem;
        ShowVerifiedEntry(entry);
    }

    private void ShellRoot_SizeChanged(object sender, SizeChangedEventArgs args)
    {
        UpdateShellLayout(args.NewSize.Width);
        UpdateIndexResearchDetailLayout(args.NewSize.Width);
    }

    /// <summary>
    /// Keeps the desktop shell usable in a narrow window without shrinking the
    /// research canvas into a dense column. The compact pane retains every
    /// navigation command as an accessible native icon; no research state or
    /// data visibility changes with this presentation-only adjustment.
    /// </summary>
    private void UpdateShellLayout(double shellWidth)
    {
        var useCompactShell = shellWidth < 1_080;
        MainContentLayout.Padding = shellWidth < 900
            ? new Thickness(14, 16, 14, 16)
            : new Thickness(24, 20, 24, 20);
        GlobalSearchBox.Width = shellWidth < 760 ? 220 : shellWidth < 1080 ? 260 : 300;
        FullIndexDetailContent.Padding = shellWidth < 900
            ? new Thickness(0, 4, 0, 20)
            : new Thickness(0, 8, 0, 24);
        SelectedIndexTitle.FontSize = shellWidth < 900 ? 24 : 28;
        DetailCommandBar.DefaultLabelPosition = shellWidth < 900
            ? CommandBarDefaultLabelPosition.Collapsed : CommandBarDefaultLabelPosition.Right;
        DetailCommandBar.HorizontalAlignment = HorizontalAlignment.Right;
        if (useCompactShell == _usesCompactShell)
        {
            return;
        }

        _usesCompactShell = useCompactShell;
        SidebarColumn.Width = useCompactShell ? new GridLength(68) : new GridLength(208);
        // The native compact pane needs its full 68 effective pixels. Keeping
        // wide-shell padding leaves only 30 pixels and clips the navigation.
        SidebarLayout.Padding = useCompactShell
            ? new Thickness(0, 24, 0, 18)
            : new Thickness(16, 24, 12, 18);
        SidebarBrandBlock.Visibility = useCompactShell ? Visibility.Collapsed : Visibility.Visible;
        SidebarWorkspaceCaption.Visibility = Visibility.Collapsed;
        WorkspaceNavigation.PaneDisplayMode = useCompactShell
            ? NavigationViewPaneDisplayMode.LeftCompact
            : NavigationViewPaneDisplayMode.Left;
        // This NavigationView owns a dedicated sidebar, not the page content.
        // Keep that pane visible even when its parent column is compact; a
        // closed overlay pane has no toggle here and makes every route vanish.
        WorkspaceNavigation.OpenPaneLength = useCompactShell ? 68 : 180;
        WorkspaceNavigation.IsPaneOpen = true;
    }

    /// <summary>
    /// Keeps the historical research surface proportionate on narrow windows while the
    /// research hierarchy remains stable: identity header, then focused research tabs.
    /// </summary>
    private void CatalogFinancialGrid_SizeChanged(object sender, SizeChangedEventArgs args)
    {
        if (sender is not Grid grid || grid.Children.Count != 6 || args.NewSize.Width <= 0) return;
        bool compact = args.NewSize.Width < 740;
        bool header = ReferenceEquals(grid, CatalogFinancialHeader);
        int columns = compact ? 4 : 6;
        if (grid.ColumnDefinitions.Count != columns)
        {
            grid.ColumnDefinitions.Clear();
            foreach (double width in compact ? new[] { 1.7, 1.2, 1.0, 1.0 } : new[] { 2.0, 1.1, 1.0, 1.0, 1.0, 1.3 })
                grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(width, GridUnitType.Star) });
        }
        int rows = compact && !header ? 2 : 1;
        if (grid.RowDefinitions.Count != rows)
        {
            grid.RowDefinitions.Clear();
            for (int i = 0; i < rows; i++) grid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        }
        grid.RowSpacing = compact ? 4 : 0;
        for (int i = 0; i < grid.Children.Count; i++)
        {
            var child = (FrameworkElement)grid.Children[i];
            child.Visibility = compact && header && i is 2 or 5 ? Visibility.Collapsed : Visibility.Visible;
            Grid.SetRow(child, compact && !header && i is 2 or 5 ? 1 : 0);
            Grid.SetColumn(child, compact ? i switch { 2 => 1, 3 => 2, 4 => 3, 5 => 0, _ => i } : i);
            if (i == 5) child.HorizontalAlignment = compact ? HorizontalAlignment.Left : HorizontalAlignment.Right;
        }
    }

    private void UpdateIndexResearchDetailLayout(double shellWidth)
    {
        HistoryPlotSurface.Height = shellWidth < 1180 ? 320 : 440;
    }

    private void DetailHeaderLayout_SizeChanged(object sender, SizeChangedEventArgs args)
    {
        // Keep long names and scaled text intact; commands get their own row
        // before the quote and identity could collide in a compact window.
        bool compact = args.NewSize.Width < 800;
        bool stacked = args.NewSize.Width < 470;
        DetailHeaderLayout.ColumnDefinitions[1].Width = stacked
            ? new GridLength(0) : new GridLength(1, GridUnitType.Star);
        Grid.SetColumn(DetailQuotePanel, stacked ? 0 : 1);
        Grid.SetRow(DetailQuotePanel, stacked ? 1 : 0);
        Grid.SetColumn(DetailCommandBar, compact && !stacked ? 0 : 2);
        Grid.SetColumnSpan(DetailCommandBar, compact && !stacked ? 3 : 1);
        Grid.SetRow(DetailCommandBar, compact && !stacked ? 1 : 0);
        Grid.SetColumnSpan(IndexResearchIdentityPanel, stacked ? 2 : 1);
        Grid.SetColumnSpan(DetailQuotePanel, stacked ? 2 : 1);
        DetailCommandBar.DefaultLabelPosition = compact
            ? CommandBarDefaultLabelPosition.Collapsed : CommandBarDefaultLabelPosition.Right;
    }

    /// <summary>
    /// Overlays only a verified monitoring state onto the immutable identity catalog.
    /// This does not add prices, metrics, source prose, valuation fields, or research conclusions.
    /// </summary>
    private static IReadOnlyList<LocalCatalogEntry> ApplyMonitoringStatus(
        IReadOnlyList<LocalCatalogEntry> entries,
        LocalMonitoringStatusSnapshotResult monitoringResult)
    {
        if (!monitoringResult.IsVerified)
        {
            return entries;
        }

        return entries.Select(entry =>
        {
            if (!monitoringResult.Entries.TryGetValue(entry.CanonicalId, out var status)
                || (status.MonitoringText == "等待校验" && string.IsNullOrWhiteSpace(status.TargetTradeDate)))
            {
                return entry;
            }

            return entry with
            {
                MonitoringText = status.MonitoringText,
                ReasonText = BuildMonitoringReasonText(status),
                MonitoringDateText = string.IsNullOrWhiteSpace(status.TargetTradeDate)
                    ? "—"
                    : FormatDate(status.TargetTradeDate),
            };
        }).ToArray();
    }

    /// <summary>
    /// Renders only date/count progress metadata from the signed local status
    /// envelope. Prices, metrics, receipts, provider text and valuation output
    /// remain outside this path and cannot enter the research surface.
    /// </summary>
    private static string BuildMonitoringReasonText(LocalMonitoringStatus status)
    {
        var parts = new List<string> { status.ReasonText };
        if (!string.IsNullOrWhiteSpace(status.LastValidTradeDate))
        {
            parts.Add($"上一有效数据日期：{FormatDate(status.LastValidTradeDate)}");
        }
        if (status.RetryCount > 0)
        {
            parts.Add($"已重试 {status.RetryCount:N0} 次");
        }
        return string.Join(" · ", parts);
    }
    private void GlobalSearchAccelerator_Invoked(KeyboardAccelerator sender, KeyboardAcceleratorInvokedEventArgs args)
    {
        GlobalSearchBox.Focus(FocusState.Programmatic);
        args.Handled = true;
    }

    private void GlobalSearchEscapeAccelerator_Invoked(KeyboardAccelerator sender, KeyboardAcceleratorInvokedEventArgs args)
    {
        ClearGlobalSearchAndReturnToNavigation();
        args.Handled = true;
    }

    private void GlobalSearchBox_TextChanged(AutoSuggestBox sender, AutoSuggestBoxTextChangedEventArgs args)
    {
        sender.ItemsSource = GlobalResearchSearch.Suggest(_verifiedCatalogEntries, _researchEvidenceSnapshot, sender.Text)
            .Where(item => item.Constituent is null || !NativeIdentityRestriction.IsRestricted(item.Constituent.CanonicalId))
            .ToArray();
    }

    private void GlobalSearchBox_SuggestionChosen(AutoSuggestBox sender, AutoSuggestBoxSuggestionChosenEventArgs args)
    {
        if (args.SelectedItem is not GlobalResearchSearchResult selected)
        {
            return;
        }

        // A suggestion object can predate a presentation refresh. Reject its
        // held parent before copying either its display text or detail context.
        if (selected.Constituent is { } heldConstituent
            && NativeIdentityRestriction.IsRestricted(heldConstituent.CanonicalId))
        {
            sender.Text = NativeIdentityRestriction.Label;
            var heldParent = _verifiedCatalogEntries.FirstOrDefault(entry =>
                string.Equals(entry.CanonicalId, heldConstituent.CanonicalId, StringComparison.Ordinal));
            if (heldParent is not null) OpenVerifiedResearchEntry(heldParent.CanonicalId);
            WorkspaceDescription.Text = NativeIdentityRestriction.Label;
            return;
        }
        if (selected.Kind == GlobalResearchSearchResultKind.Constituent
            && selected.Constituent is { } constituent)
        {
            if (!_researchEvidenceSnapshot.IsVerified
                || !_researchEvidenceSnapshot.ConstituentSearchEntries.Contains(constituent)) return;
            var parentIndex = _verifiedCatalogEntries.FirstOrDefault(entry =>
                string.Equals(entry.CanonicalId, constituent.CanonicalId, StringComparison.Ordinal));
            if (parentIndex is not null && OpenVerifiedResearchEntry(parentIndex.CanonicalId))
            {
                sender.Text = GlobalResearchSearchResult.ForConstituent(constituent).DisplayText;
                WorkspaceDescription.Text = $"个股检索：{constituent.StockName}（{constituent.StockCode}）属于已核验成分资料；行业：{constituent.Industry}；资料日期：{FormatDate(constituent.AsOfDate)}。不展示价格、权重、估值或投资结论。";
            }
            return;
        }

        if (selected.Kind == GlobalResearchSearchResultKind.RestrictedStock)
        {
            WorkspaceDescription.Text = "股票检索受限：尚无经审核并通过本机完整性校验的成分资料，不能返回个股归属、价格、权重或结论。";
            ResearchModelStatus.Text = "个股资料：待导入已审核的本地成分证据；正式估值未开放";
            return;
        }

        if (selected.Kind == GlobalResearchSearchResultKind.Index && selected.IndexEntry is not null)
        {
            if (OpenVerifiedResearchEntry(selected.IndexEntry.CanonicalId))
            {
                var current = _verifiedCatalogEntries.FirstOrDefault(entry => entry.CanonicalId == selected.IndexEntry.CanonicalId);
                if (current is not null) sender.Text = VerifiedCatalogSearch.Format(current);
            }
        }
    }

    private void GlobalSearchBox_KeyDown(object sender, KeyRoutedEventArgs args)
    {
        if (args.Key != Windows.System.VirtualKey.Escape)
        {
            return;
        }

        ClearGlobalSearchAndReturnToNavigation();
        args.Handled = true;
    }

    /// <summary>
    /// Clears only local suggestion state and returns keyboard focus to the
    /// current navigation item. No query is sent and no research state changes.
    /// </summary>
    private void ClearGlobalSearchAndReturnToNavigation()
    {
        GlobalSearchBox.Text = string.Empty;
        GlobalSearchBox.ItemsSource = null;
        var selectedNavigationItem = WorkspaceNavigation.MenuItems
            .OfType<NavigationViewItem>()
            .FirstOrDefault(item => item.IsSelected)
            ?? WorkspaceNavigation.SelectedItem as NavigationViewItem;
        if (selectedNavigationItem is not null)
        {
            selectedNavigationItem.Focus(FocusState.Keyboard);
            return;
        }

        WorkspaceNavigation.Focus(FocusState.Keyboard);
    }

    private void CatalogCategoryFilter_SelectionChanged(object sender, SelectionChangedEventArgs args)
    {
        ApplyCatalogCategoryFilter();
    }

    private void CatalogIndicatorsOnly_Changed(object sender, RoutedEventArgs args) => ApplyCatalogCategoryFilter();

    private void ApplyCatalogCategoryFilter()
    {
        if (CatalogList is null || CatalogSourceCategoryFilter is null || CatalogCategoryFilter is null)
        {
            return;
        }

        var sourceCategory = (CatalogSourceCategoryFilter.SelectedItem as ComboBoxItem)?.Tag as string;
        var researchCategory = (CatalogCategoryFilter.SelectedItem as ComboBoxItem)?.Tag as string;
        // Browsing facets are separate from the evidence-bound financial model taxonomy.
        var entries = CatalogBrowseTaxonomy.Filter(_verifiedCatalogEntries, sourceCategory, researchCategory);
        var rows = entries.Select(ToCatalogBrowseRow).ToArray();
        IReadOnlyList<VerifiedCatalogBrowseRow> visibleRows = CatalogAvailability.Order(rows, CatalogIndicatorsOnly?.IsChecked == true)
            .OrderByDescending(CatalogAvailability.HasIndicators)
            .ThenBy(row => row.CurrentPointText == "—")
            .ThenBy(row => CatalogBrowseTaxonomy.Priority(row.Entry))
            .ThenBy(row => row.CanonicalId, StringComparer.Ordinal)
            .ToArray();
        CatalogList.ItemsSource = visibleRows;
        if (CatalogAvailabilitySummary is not null)
        {
            CatalogAvailabilitySummary.Text = $"同日 PE/PB：{rows.Count(CatalogAvailability.HasIndicators):N0} 个";
            ToolTipService.SetToolTip(CatalogAvailabilitySummary, "仅统计通过原校验的同日指标，不表示正式估值开放；较早日期的数据可在指数详情查看。");
        }
        if (CatalogNoMatches is not null)
        {
            CatalogNoMatches.Visibility = visibleRows.Count == 0 && _verifiedCatalogEntries.Count > 0
                ? Visibility.Visible : Visibility.Collapsed;
            CatalogNoMatches.Text = CatalogIndicatorsOnly?.IsChecked == true
                ? "暂无已核验的同日估值指标，可取消筛选查看行情"
                : "该分类暂无指数";
        }
        var isAllSourceCategories = string.IsNullOrWhiteSpace(sourceCategory);
        var isAllResearchCategories = string.IsNullOrWhiteSpace(researchCategory);
        CatalogPanelTitle.Text = isAllSourceCategories && isAllResearchCategories
            ? "全部指数"
            : $"{(isAllResearchCategories ? sourceCategory : researchCategory)}";
        CatalogFilterSummary.Text = $"{visibleRows.Count:N0} 个指数 · 点击查看详情";
        foreach (var button in CatalogCategoryQuickFilters.Children.OfType<Button>())
        {
            var selected = string.Equals(button.Tag as string, researchCategory ?? string.Empty, StringComparison.Ordinal);
            button.Background = (SolidColorBrush)Application.Current.Resources[selected ? "GuanlanBrandSurfaceBrush" : "GuanlanPanelRaisedBrush"];
            button.Foreground = (SolidColorBrush)Application.Current.Resources[selected ? "GuanlanInfoBrush" : "GuanlanSecondaryTextBrush"];
        }
    }

    /// <summary>
    /// Builds the filter from the verified identity-only snapshot. No source text, market value,
    /// receipt, provider response, or database field participates in this UI surface.
    /// </summary>
    private void PopulateCatalogCategories()
    {
        CatalogSourceCategoryFilter.Items.Clear();
        CatalogCategoryFilter.Items.Clear();
        CatalogCategoryQuickFilters.Children.Clear();
        CatalogSourceCategoryFilter.Items.Add(new ComboBoxItem { Content = "全部类型", Tag = string.Empty });
        foreach (var sourceCategory in _verifiedCatalogEntries
            .Select(CatalogBrowseTaxonomy.Type)
            .Where(category => !string.IsNullOrWhiteSpace(category))
            .Distinct(StringComparer.CurrentCulture)
            .OrderBy(category => category, StringComparer.CurrentCulture))
        {
            CatalogSourceCategoryFilter.Items.Add(new ComboBoxItem { Content = sourceCategory, Tag = sourceCategory });
        }

        CatalogCategoryFilter.Items.Add(new ComboBoxItem { Content = "全部行业", Tag = string.Empty });
        var allButton = new Button { Content = "全部行业", Tag = string.Empty, Padding = new Thickness(10, 4, 10, 4), Margin = new Thickness(0, 0, 8, 6), HorizontalAlignment = HorizontalAlignment.Stretch, VerticalAlignment = VerticalAlignment.Stretch, MinWidth = 0, FontSize = 14 };
        allButton.Click += CatalogCategoryQuickFilter_Click;
        CatalogCategoryQuickFilters.Children.Add(allButton);
        foreach (var summary in CatalogBrowseTaxonomy.Sectors(_verifiedCatalogEntries))
        {
            CatalogCategoryFilter.Items.Add(new ComboBoxItem { Content = summary.Sector, Tag = summary.Sector });
            var categoryButton = new Button
            {
                Content = $"{summary.Sector} · {summary.Count:N0}",
                Tag = summary.Sector,
                Padding = new Thickness(10, 4, 10, 4),
                Margin = new Thickness(0, 0, 6, 6),
                HorizontalAlignment = HorizontalAlignment.Stretch,
                VerticalAlignment = VerticalAlignment.Stretch,
                MinWidth = 0,
                FontSize = 14,
            };
            ToolTipService.SetToolTip(categoryButton, $"{summary.Sector} · {summary.Count:N0} 个目录指数");
            AutomationProperties.SetName(categoryButton, $"筛选{summary.Sector}，{summary.Count:N0}个目录指数");
            categoryButton.Click += CatalogCategoryQuickFilter_Click;
            CatalogCategoryQuickFilters.Children.Add(categoryButton);
        }

        CatalogSourceCategoryFilter.SelectedIndex = 0;
        CatalogCategoryFilter.SelectedIndex = 0;
    }

    private void CatalogCategoryQuickFilter_Click(object sender, RoutedEventArgs args)
    {
        if (sender is not Button { Tag: string category } || CatalogCategoryFilter is null)
        {
            return;
        }

        var matchingItem = CatalogCategoryFilter.Items
            .OfType<ComboBoxItem>()
            .FirstOrDefault(item => string.Equals(item.Tag as string, category, StringComparison.CurrentCulture));
        if (matchingItem is null)
        {
            return;
        }

        CatalogCategoryFilter.SelectedItem = matchingItem;
        CatalogCategoryFilter.Focus(FocusState.Programmatic);
    }

    /// <summary>
    /// Makes retained local coverage visible without reclassifying it as an as-of market date.
    /// The signed coverage envelope is the only additional input; the desktop never opens
    /// runtime SQLite, a provider response, or a price series for this table.
    /// </summary>
    private VerifiedCatalogBrowseRow ToCatalogBrowseRow(LocalCatalogEntry entry)
    {
        return VerifiedCatalogMarketPresentation.Apply(
            BuildCatalogBrowseRow(entry), _monitoringMarketSnapshot, _runtimeMetricObservationSnapshot)
            with { BrowseLabel = CatalogBrowseTaxonomy.Sector(entry) is { Length: > 0 } sector
                ? sector : CatalogBrowseTaxonomy.Type(entry) };
    }

    private VerifiedCatalogBrowseRow BuildCatalogBrowseRow(LocalCatalogEntry entry)
    {
        if (NativeIdentityRestriction.IsRestricted(entry.CanonicalId))
            return new VerifiedCatalogBrowseRow(NativeIdentityRestriction.Present(entry),
                VerifiedCatalogResearchTaxonomy.ResolveCategory(entry), NativeIdentityRestriction.Label);
        // The first-five price envelope is a hash-verified retained-history source in its own right.
        // Prefer it when available so a directory row cannot incorrectly say “未保留” while the
        // matching detail page can render the same retained series. This remains coverage metadata,
        // never a current market date or a valuation input.
        if (_historicalPriceSnapshot.IsVerified
            && _historicalPriceSnapshot.Series.TryGetValue(entry.CanonicalId, out var historicalSeries))
        {
            return new VerifiedCatalogBrowseRow(
                entry,
                VerifiedCatalogResearchTaxonomy.ResolveCategory(entry),
                $"{FormatDate(historicalSeries.StartDate)} 至 {FormatDate(historicalSeries.EndDate)} · {historicalSeries.RetainedPointCount:N0} 个已保留点位（图线采样 {historicalSeries.Points.Count:N0} 点）");
        }

        if (_historicalCoverageSnapshot.IsVerified
            && _historicalCoverageSnapshot.Entries.TryGetValue(entry.CanonicalId, out var coverage))
        {
            return new VerifiedCatalogBrowseRow(
                entry,
                VerifiedCatalogResearchTaxonomy.ResolveCategory(entry),
                $"{FormatDate(coverage.StartDate)} 至 {FormatDate(coverage.EndDate)} · {coverage.PointCount:N0} 点");
        }

        return new VerifiedCatalogBrowseRow(entry, VerifiedCatalogResearchTaxonomy.ResolveCategory(entry), "未保留");
    }

    private static string FormatDate(string? compactDate) =>
        compactDate is { Length: 8 }
            ? $"{compactDate[..4]}-{compactDate[4..6]}-{compactDate[6..]}"
            : "待校验";

    private void CatalogList_ItemClick(object sender, ItemClickEventArgs args)
    {
        if (args.ClickedItem is VerifiedCatalogBrowseRow { Entry: var entry })
        {
            WorkspaceNavigation.SelectedItem = IndexResearchNavigationItem;
            ShowVerifiedEntry(entry);
        }
    }

    /// <summary>
    /// Projects only the user's screenshot request alongside the independently trusted local catalog.
    /// Missing mappings remain visibly restricted; this method does not create identities, write the
    /// database, or infer a model.
    /// </summary>
    private void RefreshScreenshotIndexResearchRequests()
    {
        var rows = ScreenshotIndexResearchRequests.Create(_verifiedCatalogEntries);
        ScreenshotIndexRequestList.ItemsSource = rows;
        var matched = rows.Count(row => row.CanOpenResearch);
        ScreenshotIndexRequestSummary.Text = $"用户提供 {rows.Count:N0} 项 · 已映射 {matched:N0} 项 · 待身份/变种核验 {rows.Count - matched:N0} 项";
    }

    private void ScreenshotIndexRequestList_ItemClick(object sender, ItemClickEventArgs args)
    {
        if (args.ClickedItem is not ScreenshotIndexResearchRequestRow { VerifiedEntry: { } entry })
        {
            return;
        }

        WorkspaceNavigation.SelectedItem = IndexResearchNavigationItem;
        ShowVerifiedEntry(entry);
    }
    private void WatchlistList_ItemClick(object sender, ItemClickEventArgs args)
    {
        if (args.ClickedItem is VerifiedCatalogBrowseRow { Entry: var entry })
        {
            WorkspaceNavigation.SelectedItem = IndexResearchNavigationItem;
            ShowVerifiedEntry(entry);
        }
    }

    /// <summary>
    /// Lets the compact operations table drill into the same identity-bound research detail.
    /// The switch is local UI navigation only: it cannot start a monitor, open SQLite, query a
    /// provider, or change a formal-valuation gate.
    /// </summary>
    private void DataCenterMonitoringList_ItemClick(object sender, ItemClickEventArgs args)
    {
        if (args.ClickedItem is not VerifiedCatalogBrowseRow { Entry: var entry })
        {
            return;
        }

        WorkspaceNavigation.SelectedItem = IndexResearchNavigationItem;
        ShowVerifiedEntry(entry);
    }

    /// <summary>
    /// Summarizes preparation gates across the verified local catalogue. This is deliberately
    /// value-free: it selects the correct per-index model route and reports evidence coverage,
    /// but cannot calculate, imply, or expose a valuation result.
    /// </summary>
    private string BuildAutomaticAssessmentPortfolioStatus(IReadOnlyList<LocalCatalogEntry> entries)
    {
        var plans = entries
            .Select(entry =>
            {
                var category = VerifiedCatalogResearchTaxonomy.ResolveCategory(entry);
                var profile = IndexResearchProfileCatalog.For(entry.CanonicalId, category);
                return AutomaticAssessmentPlanner.Create(
                    entry,
                    profile,
                    category,
                    _metricCoverageSnapshot,
                    _historicalCoverageSnapshot);
            })
            .ToArray();

        var modelRegistered = plans.Count(plan => plan.IsModelRegistered);
        var metricReady = plans.Count(plan => plan.HasRequiredMetricCoverage);
        var historyReady = plans.Count(plan => plan.HasRequiredHistoricalCoverage);
        var distinctMethods = plans
            .Where(plan => plan.IsModelRegistered)
            .Select(plan => plan.AssessmentMethod)
            .Distinct(StringComparer.Ordinal)
            .Count();
        return $"{modelRegistered:N0}/{entries.Count:N0} 条已匹配模型 / {distinctMethods:N0} 类评估方法；"
            + $"{metricReady:N0} 条所需字段满足；{historyReady:N0} 条历史门槛满足；"
            + "0 条正式估值开放";
    }

    /// <summary>
    /// Reports only prerequisite coverage for a future point-in-time backtest.
    /// Formal valuation history is intentionally not read here: until its own
    /// independent gate exists, no strategy route is allowed to execute.
    /// </summary>
    private string BuildBacktestReadinessStatus(IReadOnlyList<LocalCatalogEntry> entries)
    {
        if (entries.Count == 0)
        {
            return "没有通过完整性校验的指数目录；回测不可运行。";
        }

        var plans = entries
            .Select(entry =>
            {
                var category = VerifiedCatalogResearchTaxonomy.ResolveCategory(entry);
                var profile = IndexResearchProfileCatalog.For(entry.CanonicalId, category);
                return AutomaticAssessmentPlanner.Create(
                    entry,
                    profile,
                    category,
                    _metricCoverageSnapshot,
                    _historicalCoverageSnapshot);
            })
            .ToArray();
        var modelReady = plans.Count(plan => plan.IsModelRegistered);
        var fieldReady = plans.Count(plan => plan.HasRequiredMetricCoverage);
        var historyReady = plans.Count(plan => plan.HasRequiredHistoricalCoverage);
        return $"{modelReady:N0}/{entries.Count:N0} 条模型已登记；{fieldReady:N0} 条字段门禁满足；"
            + $"{historyReady:N0} 条基础历史门槛满足；0 条具备点时估值历史，因此 0 条可执行策略回测。";
    }

    /// <summary>
    /// Converts only the controlled, value-free audit codes into concise Chinese
    /// reasons. Unknown codes are never reflected into the desktop UI.
    /// </summary>
    private string BuildRetainedMetricAuditText(string canonicalId)
    {
        if (!_retainedMetricAuditSnapshot.IsVerified)
        {
            return "字段审计摘要未通过完整性校验，继续保持受限。";
        }
        if (!_retainedMetricAuditSnapshot.EntriesByCanonicalId.TryGetValue(canonicalId, out var entries)
            || entries.Count == 0)
        {
            return "尚无该身份的保留字段审计记录。";
        }
        var reasons = entries
            .SelectMany(item => item.BlockingGates)
            .Distinct(StringComparer.Ordinal)
            .Select(gate => gate switch
            {
                "definition_shape_not_stable" => "字段定义形态不稳定",
                "unit_not_mapped_to_controlled_definition" => "单位未映射到受控定义",
                "price_variant_not_verified" => "PR/TR 未核验",
                "latest_receipt_missing" => "末条来源回执缺失",
                "latest_receipt_incomplete" => "末条来源回执不完整",
                "per_row_receipt_digest_not_available" => "历史行未绑定回执摘要",
                _ => "受控审计未通过",
            })
            .ToArray();
        return $"字段审计：{string.Join("、", entries.Select(item => item.FieldName))} 均受限（{string.Join("；", reasons)}）。";
    }

    private string BuildRuntimeMetricObservationText(string canonicalId)
    {
        if (NativeIdentityRestriction.IsRestricted(canonicalId)) return NativeIdentityRestriction.Label;
        // Current values are allowed only through the authenticated runtime projection.
        // Retained observations remain a separate historical/audit surface below and must
        // never be relabelled as a current automatically refreshed metric feed.
        return MonitoringMetricPresentation.Build(_runtimeMetricObservationSnapshot, canonicalId);
    }
    private string BuildRetainedMetricObservationText(string canonicalId)
    {
        if (NativeIdentityRestriction.IsRestricted(canonicalId)) return NativeIdentityRestriction.Label;
        if (!_retainedMetricObservationSnapshot.IsVerified)
        {
            return "历史基础数值：完整性校验未通过，未展示。";
        }
        if (!_retainedMetricObservationSnapshot.Entries.TryGetValue(canonicalId, out var observations)
            || observations.Count == 0)
        {
            return "历史基础数值：暂无可展示的保留记录。";
        }
        var values = observations.Select(observation =>
            $"{observation.Metric} {observation.Value:0.00}x（{observation.DataDate[..4]}-{observation.DataDate[4..6]}-{observation.DataDate[6..]}）");
        return $"历史基础数值（待口径审计，不作为正式估值输入）：{string.Join(" · ", values)}。";
    }

    private void ShowVerifiedEntry(LocalCatalogEntry entry)
    {
        if (_startupLoad.IsLoading) return;
        if (_catalogSnapshot.CacheExpiresAt is { } expiry && expiry <= DateTimeOffset.UtcNow)
        {
            MainPage_Loaded(this, new RoutedEventArgs());
            return;
        }
        if (!_catalogSnapshot.IsVerifiedRestrictedCatalog
            || !_catalogSnapshot.Entries.Any(identity => identity.CanonicalId == entry.CanonicalId)) return;
        var currentEntry = _verifiedCatalogEntries.FirstOrDefault(identity => identity.CanonicalId == entry.CanonicalId);
        if (currentEntry is null) return;
        entry = currentEntry;
        if (entry.CanonicalId.Contains("930903", StringComparison.Ordinal))
        {
            ShowPermanentIdentityRestriction();
            return;
        }
        _showingPermanentIdentityRestriction = false;
        UpdateCatalogRecoveryState();
        if (NativeIdentityRestriction.IsRestricted(entry.CanonicalId))
        {
            ShowIdentityRestrictedEntry(entry);
            return;
        }
        RestoreIdentitySurfaces();
        var researchCategory = VerifiedCatalogResearchTaxonomy.ResolveCategory(entry);
        var profile = IndexResearchProfileCatalog.For(entry.CanonicalId, researchCategory);
        var assessmentPlan = CreateAutomaticAssessmentPlan(entry, researchCategory, profile);
        WorkspaceTitle.Text = "指数研究";
        WorkspaceDescription.Text = $"{entry.CanonicalId} · {researchCategory}";
        ResearchModelStatus.Text = $"模型范围：{profile.ModelName} · {profile.MetricScope} · {profile.FormalValuationText}";
        IndexResearchDetailPanel.Visibility = Visibility.Visible;
        // An index selection opens one continuous, scrollable research dossier.
        // The specialist tabs remain available for focused work, but no longer
        // force the user to assemble basic facts across separate small panels.
        IndexResearchTabs.SelectedIndex = 0;
        SelectedIndexTitle.Text = entry.DisplayName;
        SelectedIndexIdentity.Text = $"{entry.CanonicalId} · {researchCategory}";
        // The signed monitoring date is distinct from retained historical coverage. Prefer the
        // former here because this is the current operational status line; the historical range
        // remains visible in the dedicated history panel below and must never be relabelled as
        // an as-of market date.
        var monitoringDataDateText = BuildSelectedIndexMonitoringDateText(entry);
        SelectedIndexDataDate.Text = !string.IsNullOrWhiteSpace(monitoringDataDateText)
            ? monitoringDataDateText
            : _historicalPriceSnapshot.IsVerified
                && _historicalPriceSnapshot.Series.TryGetValue(entry.CanonicalId, out var history)
                ? $"基础历史数据截至：{history.EndDate[..4]}-{history.EndDate[4..6]}-{history.EndDate[6..]}（待来源与口径审计）"
                : _historicalCoverageSnapshot.IsVerified
                     && _historicalCoverageSnapshot.Entries.TryGetValue(entry.CanonicalId, out var coverage)
                     ? $"基础历史覆盖：{coverage.StartDate[..4]}-{coverage.StartDate[4..6]}-{coverage.StartDate[6..]} 至 {coverage.EndDate[..4]}-{coverage.EndDate[4..6]}-{coverage.EndDate[6..]} · {coverage.PointCount:N0} 个点位（待审计）"
                      : "基础数据日期：待校验";
        UpdateSelectedIndexMarketQuote(entry.CanonicalId);
        SelectedIndexMetricCoverageStatus.Text = BuildSelectedIndexMetricStatus(entry.CanonicalId);
        SelectedIndexMonitoringStatus.Text = entry.MonitoringText;
        SelectedIndexIdentityStage.Text = "已验证";
        SelectedIndexMonitoringStage.Text = entry.MonitoringText;
        SelectedIndexEvidenceStage.Text = BuildResearchEvidenceStageText(assessmentPlan);
        SelectedIndexSourceStatus.Text = entry.SourceText;
        SelectedIndexMonitoringDetail.Text = BuildSelectedIndexMonitoringDetail(entry);
        SelectedIndexModelStatus.Text = profile.ModelName;
        SelectedIndexAssessmentReadiness.Text = assessmentPlan.ReadinessText;
        SelectedIndexModelGate.Text = assessmentPlan.IsModelRegistered
            ? $"模型匹配：已登记 · {assessmentPlan.ModelFamily} · 方案：{assessmentPlan.AssessmentRouteId} · 路由：{assessmentPlan.RoutingBasis}"
            : "模型匹配：未登记或身份禁配";
        SelectedIndexMetricGate.Text = assessmentPlan.HasRequiredMetricCoverage
            ? "字段口径：已核验（字段、定义、单位、PR/TR 与来源回执）"
            : assessmentPlan.BlockingGates.FirstOrDefault(gate => gate.Contains("基础字段", StringComparison.Ordinal))
                ?? "字段口径：未满足该指数专属模型要求";
        var verifiedHistoryPointCount = _historicalCoverageSnapshot.IsVerified
            && _historicalCoverageSnapshot.Entries.TryGetValue(entry.CanonicalId, out var verifiedCoverage)
            ? verifiedCoverage.PointCount
            : 0;
        SelectedIndexHistoryGate.Text = assessmentPlan.HasRequiredHistoricalCoverage
            ? $"历史覆盖：已核验 {verifiedHistoryPointCount:N0} 点（模型最低要求 {assessmentPlan.MinimumHistoryPoints:N0} 点）"
            : assessmentPlan.BlockingGates.FirstOrDefault(gate => gate.StartsWith("历史", StringComparison.Ordinal))
                ?? "历史覆盖：尚未通过该指数模型门槛";
        SelectedIndexFormalGate.Text = assessmentPlan.IsFormalEvaluationEligible
            ? "正式估值：已开放"
            : "估值暂不可用";
        SelectedIndexFormalGateDetail.Text = assessmentPlan.IsFormalEvaluationEligible
            ? "当前模型、来源、口径、历史与独立验收均已通过。"
            : "完成模型、来源、口径、历史与独立验收后开放。";
        SelectedIndexFormalOverviewStatus.Text = assessmentPlan.IsFormalEvaluationEligible
            ? "正式估值已开放"
            : "正式估值未开放";
        SelectedIndexValuationStage.Text = assessmentPlan.IsFormalEvaluationEligible
            ? "已开放"
            : "未开放";
        var formalStatusBrush = (Brush)Application.Current.Resources[
            assessmentPlan.IsFormalEvaluationEligible
                ? "GuanlanInfoBrush"
                : "GuanlanRestrictedBrush"];
        SelectedIndexFormalOverviewStatus.Foreground = formalStatusBrush;
        SelectedIndexFormalGate.Foreground = formalStatusBrush;
        SelectedIndexValuationStage.Foreground = formalStatusBrush;
        SelectedIndexEvidenceStage.Foreground = assessmentPlan.HasRequiredMetricCoverage
            && assessmentPlan.HasRequiredHistoricalCoverage
            ? (Brush)Application.Current.Resources["GuanlanInfoBrush"]
            : (Brush)Application.Current.Resources["GuanlanPrimaryTextBrush"];
        SelectedIndexAssessmentRequirements.Text = assessmentPlan.IsModelRegistered
            ? $"所需数据：{string.Join("、", assessmentPlan.RequiredMetrics)}；最低历史样本：{assessmentPlan.MinimumHistoryPoints:N0} 个点位。"
            : "所需数据：身份禁配或模型尚未登记，停止字段匹配与正式估值。";
        RefreshSelectedIndexEvidenceMatrix(entry.CanonicalId, assessmentPlan);
        RefreshSelectedIndexResearchEvidenceMatrix(entry.CanonicalId);
        var valuationComponents = assessmentPlan.EvaluationComponents
            .Where(component => component.Role == "valuation")
            .Select(component => component.Metric)
            .ToArray();
        var contextComponents = assessmentPlan.EvaluationComponents
            .Where(component => component.Role == "context")
            .Select(component => component.Metric)
            .ToArray();
        SelectedIndexValuationFramework.Text = assessmentPlan.IsModelRegistered
            ? $"估值重点：{(valuationComponents.Length > 0 ? string.Join("、", valuationComponents) : "待登记")}" 
            : "估值重点：待模型登记";
        // The catalogue deliberately has no inception-date or constituent payload.  Keep those
        // facts visible as explicit evidence gaps instead of inferring them from a display name,
        // a research category, or an unrelated product record.
        SelectedIndexInceptionStatus.Text = BuildResearchInceptionText(entry.CanonicalId);
        SelectedIndexIndustryFocusStatus.Text = string.Equals(entry.Category, researchCategory, StringComparison.CurrentCulture)
            ? $"目录类别 / 研究分类：{researchCategory}"
            : $"目录类别：{entry.Category} · 研究分类：{researchCategory}";
        SelectedIndexConstituentOverview.Text = BuildConstituentOverviewText(entry.CanonicalId);
        SelectedIndexAssessmentMethod.Text = assessmentPlan.IsModelRegistered
            ? $"自动评估方法：{assessmentPlan.AssessmentMethod}。估值位置指标：{(valuationComponents.Length > 0 ? string.Join("、", valuationComponents) : "尚未登记定量结构")}；质量/周期核验：{string.Join("、", contextComponents)}。"
            : $"自动评估方法：{assessmentPlan.AssessmentMethod}。";
        SelectedIndexAssessmentVersion.Text = assessmentPlan.IsModelRegistered
            ? $"方法版本：{assessmentPlan.ModelVersion}（本地规则登记册已校验）。"
            : "方法版本：未登记；不允许回退套用其他指数的评估公式。";
        SelectedIndexAssessmentGuardrail.Text = $"当前门禁：{string.Join("；", assessmentPlan.BlockingGates)}。规则边界：{assessmentPlan.Guardrail}";
        SelectedIndexProductStatus.Text = BuildProductMappingText(entry.CanonicalId);
        SelectedIndexConstituentStatus.Text = BuildConstituentText(entry.CanonicalId);
        UpdateLocalResearchBrief(entry, profile, assessmentPlan);
        _selectedCanonicalId = entry.CanonicalId;
        UpdateWatchlistControls();
        UpdateHistoricalPoints(entry.CanonicalId);
        UpdateResearchDataWorkspace(entry, researchCategory, assessmentPlan, valuationComponents, contextComponents);
        UpdateHistoricalValuationWorkspace(entry.CanonicalId, assessmentPlan, valuationComponents, contextComponents);
        UpdateFullIndexDetailWorkspace();
        IndexResearchDetailPanel.StartBringIntoView();
    }

    /// <summary>
    /// Describes the availability of an index-specific historical valuation
    /// series without turning retained metric observations into PE/PB bands,
    /// percentiles, scores, or a generic valuation curve.  A real chart can be
    /// attached here only after the selected model's same-definition history
    /// passes its source, unit, PR/TR, PIT and independent acceptance gates.
    /// </summary>
    private void UpdateHistoricalValuationWorkspace(
        string canonicalId,
        AutomaticAssessmentPlan assessmentPlan,
        IReadOnlyList<string> valuationComponents,
        IReadOnlyList<string> contextComponents)
    {
        var requiredInputs = assessmentPlan.IsModelRegistered
            ? string.Join("、", assessmentPlan.RequiredMetrics)
            : "待模型登记";
        var valuationInputs = valuationComponents.Count > 0
            ? string.Join("、", valuationComponents)
            : "待登记";
        var contextInputs = contextComponents.Count > 0
            ? string.Join("、", contextComponents)
            : "无额外上下文字段";

        UpdateHistoricalValuationFieldLedger(canonicalId, assessmentPlan, valuationComponents, contextComponents);

        if (_metricCoverageSnapshot.IsVerified
            && _metricCoverageSnapshot.Entries.TryGetValue(canonicalId, out var metricCoverage)
            && metricCoverage.FieldCoverageByName.Count > 0)
        {
            var fieldCoverage = metricCoverage.FieldCoverageByName.Values
                .OrderBy(coverage => coverage.FieldName, StringComparer.CurrentCulture)
                .Select(coverage => $"{coverage.FieldName} {coverage.RecordCount:N0} 条 · {FormatDate(coverage.StartDate)} — {FormatDate(coverage.EndDate)}")
                .ToArray();
            SelectedIndexHistoricalValuationStatus.Text = "历史字段覆盖待审计";
            SelectedIndexHistoricalValuationDetail.Text = $"本机保留：{string.Join("；", fieldCoverage)}。这些是历史字段覆盖，不是同定义估值历史；在来源、单位、PR/TR、回执、PIT 与模型验收完成前，不绘制估值曲线、百分位或估值带。模型估值输入：{valuationInputs}；质量/周期核验：{contextInputs}。";
            return;
        }

        if (_metricCoverageSnapshot.IsVerified
            && _metricCoverageSnapshot.Entries.TryGetValue(canonicalId, out metricCoverage))
        {
            SelectedIndexHistoricalValuationStatus.Text = "历史字段覆盖摘要待细化";
            SelectedIndexHistoricalValuationDetail.Text = $"本机保留 {string.Join("、", metricCoverage.FieldNames)} 共 {metricCoverage.RecordCount:N0} 条，{FormatDate(metricCoverage.StartDate)} — {FormatDate(metricCoverage.EndDate)}。当前摘要尚未按字段拆分日期与记录数；待受控摘要升级后会在此逐字段展示。它们仍不是同定义估值历史，不绘制估值曲线、百分位或估值带。模型估值输入：{valuationInputs}；质量/周期核验：{contextInputs}。";
            return;
        }

        if (_retainedMetricObservationSnapshot.IsVerified
            && _retainedMetricObservationSnapshot.Entries.TryGetValue(canonicalId, out var retainedObservations)
            && retainedObservations.Count > 0)
        {
            var fields = retainedObservations
                .Select(observation => observation.Metric)
                .Distinct(StringComparer.OrdinalIgnoreCase)
                .OrderBy(metric => metric, StringComparer.CurrentCulture)
                .ToArray();
            var dates = retainedObservations
                .Select(observation => observation.DataDate)
                .Where(date => !string.IsNullOrWhiteSpace(date))
                .Distinct(StringComparer.Ordinal)
                .OrderBy(date => date, StringComparer.Ordinal)
                .ToArray();
            SelectedIndexHistoricalValuationStatus.Text = "保留基础观测待审计";
            SelectedIndexHistoricalValuationDetail.Text = $"本机保留 {retainedObservations.Count:N0} 条 {string.Join("、", fields)} 观测（{string.Join("、", dates.Select(FormatDate))}）；尚无同定义历史序列，不绘制估值曲线、百分位或估值带。模型估值输入：{valuationInputs}；质量/周期核验：{contextInputs}。";
            return;
        }

        SelectedIndexHistoricalValuationStatus.Text = "历史估值序列待接入";
        SelectedIndexHistoricalValuationDetail.Text = assessmentPlan.IsModelRegistered
            ? $"该指数须先取得并审计同定义历史序列：{requiredInputs}。估值位置输入：{valuationInputs}；质量/周期核验：{contextInputs}。当前不绘制伪历史估值曲线。"
            : "该身份尚未完成模型登记，因此历史估值序列和图形均保持关闭。";
    }

    /// <summary>
    /// Consolidates the four independently evidenced research layers into one
    /// analyst-facing table. It reuses only authenticated local projections:
    /// retained coverage is never relabelled as a formal valuation, and product
    /// or constituent coverage remains count-only evidence rather than advice.
    /// </summary>
    private void UpdateResearchDataWorkspace(
        LocalCatalogEntry entry,
        string researchCategory,
        AutomaticAssessmentPlan assessmentPlan,
        IReadOnlyList<string> valuationComponents,
        IReadOnlyList<string> contextComponents)
    {
        ResearchDataIdentity.Text = $"{entry.DisplayName} · {entry.CanonicalId}";
        ResearchDataClassification.Text = string.Equals(entry.Category, researchCategory, StringComparison.CurrentCulture)
            ? $"目录类别 / 研究分类：{researchCategory}"
            : $"目录类别：{entry.Category} · 研究分类：{researchCategory}";
        ResearchDataInception.Text = BuildResearchInceptionText(entry.CanonicalId);

        ResearchDataMarketState.Text = entry.MonitoringText;
        var currentQuote = SelectedIndexMonitoringMarket.Text;
        var currentDate = SelectedIndexMarketDate.Text;
        ResearchDataMarketCoverage.Text = string.IsNullOrWhiteSpace(currentDate)
            ? currentQuote
            : $"{currentQuote} · {currentDate}";

        if (_queriedHistoryCoverage.TryGetValue(entry.CanonicalId, out var queriedCoverage))
        {
            ResearchDataHistoryState.Text = "已保留（待审计）";
            ResearchDataHistoryCoverage.Text = queriedCoverage;
        }
        else if (_historicalPriceSnapshot.IsVerified
            && _historicalPriceSnapshot.Series.TryGetValue(entry.CanonicalId, out var history))
        {
            ResearchDataHistoryState.Text = "已保留（待审计）";
            ResearchDataHistoryCoverage.Text = $"{FormatDate(history.StartDate)} — {FormatDate(history.EndDate)} · {history.RetainedPointCount:N0} 个交易日点位";
        }
        else if (_historicalCoverageSnapshot.IsVerified
                 && _historicalCoverageSnapshot.Entries.TryGetValue(entry.CanonicalId, out var historyCoverage))
        {
            ResearchDataHistoryState.Text = "覆盖已保留";
            ResearchDataHistoryCoverage.Text = $"{FormatDate(historyCoverage.StartDate)} — {FormatDate(historyCoverage.EndDate)} · {historyCoverage.PointCount:N0} 个交易日点位（待来源与口径审计）";
        }
        else
        {
            ResearchDataHistoryState.Text = "待校验";
            ResearchDataHistoryCoverage.Text = "尚无可展示的本机历史记录";
        }

        if (_metricCoverageSnapshot.IsVerified
            && _metricCoverageSnapshot.Entries.TryGetValue(entry.CanonicalId, out var metricCoverage))
        {
            ResearchDataMetricState.Text = assessmentPlan.HasRequiredMetricCoverage
                ? "模型字段已核验"
                : metricCoverage.HasVerifiedDefinitionEvidence
                    ? "字段已保留"
                    : "字段待口径审计";
            var fields = metricCoverage.FieldNames
                .Where(field => !string.IsNullOrWhiteSpace(field))
                .Distinct(StringComparer.OrdinalIgnoreCase)
                .OrderBy(field => field, StringComparer.CurrentCulture)
                .ToArray();
            var fieldText = fields.Length == 0 ? "字段名待校验" : string.Join("、", fields);
            ResearchDataMetricCoverage.Text = $"{fieldText} · {metricCoverage.RecordCount:N0} 条 · 截至 {FormatDate(metricCoverage.EndDate)}";
        }
        else
        {
            ResearchDataMetricState.Text = "待核验";
            ResearchDataMetricCoverage.Text = assessmentPlan.IsModelRegistered
                ? $"模型要求：{string.Join("、", assessmentPlan.RequiredMetrics)}"
                : "该身份尚未登记可审计的模型字段";
        }

        var researchEvidence = new List<string>();
        if (_researchEvidenceSnapshot.IsVerified
            && _researchEvidenceSnapshot.Constituents.TryGetValue(entry.CanonicalId, out var constituentCoverage))
        {
            researchEvidence.Add($"成分 {constituentCoverage.ConstituentCount:N0} · 行业 {constituentCoverage.IndustryCount:N0} · {FormatDate(constituentCoverage.AsOfDate)}");
        }
        if (_researchEvidenceSnapshot.IsVerified
            && _researchEvidenceSnapshot.ProductMappings.TryGetValue(entry.CanonicalId, out var productCoverage))
        {
            researchEvidence.Add($"ETF {productCoverage.EtfCount:N0} · 场外基金 {productCoverage.OffExchangeFundCount:N0} · {FormatDate(productCoverage.AsOfDate)}");
        }
        ResearchDataResearchState.Text = researchEvidence.Count > 0 ? "摘要已核验" : "待受信资料";
        ResearchDataResearchCoverage.Text = researchEvidence.Count > 0
            ? string.Join("；", researchEvidence)
            : "成分、行业、代表产品及编制资料尚无经审阅的本机证据。";

        ResearchDataValuationState.Text = assessmentPlan.IsFormalEvaluationEligible ? "已开放" : "未开放";
        ResearchDataValuationState.Foreground = (Brush)Application.Current.Resources[
            assessmentPlan.IsFormalEvaluationEligible ? "GuanlanInfoBrush" : "GuanlanRestrictedBrush"];
        ResearchDataValuationCoverage.Text = assessmentPlan.IsFormalEvaluationEligible
            ? "模型、字段、历史与独立验收均已通过。"
            : $"待关闭：{string.Join("；", assessmentPlan.BlockingGates.Take(3))}";

        ResearchDataModelTitle.Text = assessmentPlan.IsModelRegistered
            ? $"{assessmentPlan.ModelFamily} · {assessmentPlan.AssessmentRouteId}"
            : "待模型登记";
        ResearchDataModelFields.Text = assessmentPlan.IsModelRegistered
            ? $"估值输入：{(valuationComponents.Count > 0 ? string.Join("、", valuationComponents) : "待登记")}" 
            : "估值输入：不允许回退套用其他指数公式";
        ResearchDataModelContext.Text = assessmentPlan.IsModelRegistered
            ? $"质量/周期核验：{(contextComponents.Count > 0 ? string.Join("、", contextComponents) : "无额外上下文字段")}" 
            : "质量/周期核验：待模型登记";
    }

    /// <summary>
    /// Shows the model-specific field inventory in the index detail view without
    /// treating retained observations as a formal valuation series. This prevents
    /// a dividend or media index from inheriting a broad-market PE/PB template.
    /// </summary>
    private void UpdateHistoricalValuationFieldLedger(
        string canonicalId,
        AutomaticAssessmentPlan assessmentPlan,
        IReadOnlyList<string> valuationComponents,
        IReadOnlyList<string> contextComponents)
    {
        if (!assessmentPlan.IsModelRegistered)
        {
            SelectedIndexHistoricalValuationFieldRows.ItemsSource = null;
            SelectedIndexHistoricalValuationFieldNotice.Text = "该身份尚未完成模型登记，不能借用其他指数的估值字段。";
            FullDetailHistoricalValuationFieldRows.ItemsSource = null;
            FullDetailHistoricalValuationNotice.Text = SelectedIndexHistoricalValuationFieldNotice.Text;
            return;
        }

        LocalMetricCoverage? metricCoverage = null;
        if (_metricCoverageSnapshot.IsVerified
            && _metricCoverageSnapshot.Entries.TryGetValue(canonicalId, out var verifiedCoverage))
        {
            metricCoverage = verifiedCoverage;
        }

        var retainedObservations = _retainedMetricObservationSnapshot.IsVerified
                                 && _retainedMetricObservationSnapshot.Entries.TryGetValue(canonicalId, out var retained)
            ? retained
            : Array.Empty<LocalRetainedMetricObservation>();
        var fields = valuationComponents
            .Select(component => new HistoricalValuationFieldDefinition(component, "估值位置输入"))
            .Concat(contextComponents.Select(component => new HistoricalValuationFieldDefinition(component, "质量/周期核验")))
            .GroupBy(definition => definition.FieldName, StringComparer.OrdinalIgnoreCase)
            .Select(group => group.First())
            .ToArray();
        var rows = fields.Select(field =>
        {
            if (metricCoverage is not null
                && metricCoverage.FieldCoverageByName.TryGetValue(field.FieldName, out var coverage))
            {
                return new HistoricalValuationFieldRow(
                    field.FieldName,
                    field.RoleText,
                    $"保留覆盖 · {coverage.RecordCount:N0} 条 · {FormatDate(coverage.StartDate)} — {FormatDate(coverage.EndDate)}",
                    "待来源/口径/PIT 审计");
            }

            if (metricCoverage is not null
                && metricCoverage.FieldNames.Contains(field.FieldName, StringComparer.OrdinalIgnoreCase))
            {
                return new HistoricalValuationFieldRow(
                    field.FieldName,
                    field.RoleText,
                    $"保留摘要 · {metricCoverage.RecordCount:N0} 条合计 · 截至 {FormatDate(metricCoverage.EndDate)}",
                    "待逐字段拆分与审计");
            }

            var observations = retainedObservations
                .Where(observation => string.Equals(observation.Metric, field.FieldName, StringComparison.OrdinalIgnoreCase))
                .OrderBy(observation => observation.DataDate, StringComparer.Ordinal)
                .ToArray();
            if (observations.Length > 0)
            {
                return new HistoricalValuationFieldRow(
                    field.FieldName,
                    field.RoleText,
                    $"保留观测 · {observations.Length:N0} 条 · 截至 {FormatDate(observations[^1].DataDate)}",
                    "待同定义历史序列");
            }

            return new HistoricalValuationFieldRow(
                field.FieldName,
                field.RoleText,
                "历史序列待接入",
                "待来源/口径/回执");
        }).ToArray();

        SelectedIndexHistoricalValuationFieldRows.ItemsSource = rows;
        SelectedIndexHistoricalValuationFieldNotice.Text = rows.Length == 0
            ? "该模型尚未登记可展示字段。"
            : "覆盖信息仅表示本机已保留的字段范围；通过来源、定义、PR/TR、回执、PIT 与模型验收前，不显示曲线、分位或结论。";
        FullDetailHistoricalValuationFieldRows.ItemsSource = rows;
        FullDetailHistoricalValuationNotice.Text = SelectedIndexHistoricalValuationFieldNotice.Text;
    }

    /// <summary>
    /// Mirrors only already-populated trusted facts into the default continuous
    /// dossier. It performs no database query, inference, or valuation action.
    /// </summary>
    private void UpdateFullDetailQuoteHeader(string canonicalId)
    {
        FullDetailMarket.Text = SelectedIndexMonitoringMarket.Text;
        bool hasQuote = !string.IsNullOrWhiteSpace(SelectedIndexMarketDate.Text);
        FullDetailMarket.FontSize = hasQuote ? 36 : 16;
        FullDetailMarket.Foreground = hasQuote
            ? SelectedIndexMonitoringMarket.Foreground : SelectedIndexMarketDate.Foreground;
        DailyResearch.SetQuoteHeader(canonicalId, hasQuote
            && _monitoringMarketSnapshot.Entries.TryGetValue(canonicalId, out var headerPoint)
                ? FormatDate(headerPoint.DataDate) : null);
        FullDetailMarketDate.Text = string.Join(" · ", new[] { SelectedIndexMarketChange.Text, SelectedIndexMarketDate.Text }
            .Where(text => !string.IsNullOrWhiteSpace(text)));
        if (string.IsNullOrWhiteSpace(FullDetailMarketDate.Text))
        {
            FullDetailMarketDate.Text = SelectedIndexMonitoringStatus.Text;
        }
    }

    private void UpdateFullIndexDetailWorkspace()
    {
        UpdateFullDetailQuoteHeader(_selectedCanonicalId ?? "");
        FullDetailModel.Text = ResearchDataModelTitle.Text;
        FullDetailModelInputs.Text = string.Join(" · ", new[] { ResearchDataModelFields.Text, ResearchDataModelContext.Text }
            .Where(text => !string.IsNullOrWhiteSpace(text)));
        FullDetailFormalGate.Text = SelectedIndexFormalOverviewStatus.Text;
        FullDetailFormalGate.Foreground = SelectedIndexFormalOverviewStatus.Foreground;
        FullDetailFormalDetail.Text = ResearchDataValuationCoverage.Text;
        FullDetailClassification.Text = ResearchDataClassification.Text;
        FullDetailInception.Text = ResearchDataInception.Text;
        FullDetailHistoryRange.Text = ResearchDataHistoryCoverage.Text;
        FullDetailResearchEvidence.Text = ResearchDataResearchCoverage.Text;
        FullDetailHistoricalValuationStatus.Text = SelectedIndexHistoricalValuationStatus.Text;
        FullDetailHistoricalValuationDetail.Text = SelectedIndexHistoricalValuationDetail.Text;
        FullDetailProductStatus.Text = SelectedIndexProductStatus.Text;
        FullDetailConstituentStatus.Text = SelectedIndexConstituentStatus.Text;
        if (FullDetailFactsheet.ShowIndex(_selectedCanonicalId) is { } facts)
        {
            FullDetailInception.Text = $"发布 {facts.LaunchDate} · 基日 {facts.BaseDate} · 基值 {facts.BaseValue:N0} · {facts.Rebalance}调样";
            FullDetailResearchEvidence.Text = $"{facts.AsOf} · {facts.SectorCount}个行业 · 前{facts.TopHoldingCount}大权重股";
            FullDetailConstituentStatus.Text = FullDetailFactsheet.HasCompleteMembership
                ? $"{facts.SampleCount}只成分名单 · {FullDetailFactsheet.MembershipAsOf}；行业与十大权重 · {facts.AsOf}。"
                : "官方月末行业分布与十大权重股见上方；完整成分清单待补。";
        }
    }

    private void FullDetailOverviewGrid_SizeChanged(object sender, SizeChangedEventArgs e)
    {
        bool compact = e.NewSize.Width < 850;
        int rowCount = compact ? 4 : 2;
        while (FullDetailOverviewGrid.RowDefinitions.Count > rowCount)
            FullDetailOverviewGrid.RowDefinitions.RemoveAt(FullDetailOverviewGrid.RowDefinitions.Count - 1);
        while (FullDetailOverviewGrid.RowDefinitions.Count < rowCount)
            FullDetailOverviewGrid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        FullDetailOverviewGrid.ColumnDefinitions[1].Width = compact ? new GridLength(0) : new GridLength(1, GridUnitType.Star);
        Grid.SetColumn(FullDetailClassificationPanel, 0); Grid.SetRow(FullDetailClassificationPanel, 0);
        Grid.SetColumn(FullDetailInceptionPanel, compact ? 0 : 1); Grid.SetRow(FullDetailInceptionPanel, compact ? 1 : 0);
        Grid.SetColumn(FullDetailHistoryPanel, 0); Grid.SetRow(FullDetailHistoryPanel, compact ? 2 : 1);
        Grid.SetColumn(FullDetailResearchEvidencePanel, compact ? 0 : 1); Grid.SetRow(FullDetailResearchEvidencePanel, compact ? 3 : 1);
    }

    private string BuildResearchInceptionText(string canonicalId)
    {
        if (_historicalPriceSnapshot.IsVerified
            && _historicalPriceSnapshot.Series.TryGetValue(canonicalId, out var history))
        {
            return $"成立日期与编制规则：待受信资料 · 本机最早可展示点位：{FormatDate(history.StartDate)}（不等于成立日期）";
        }

        if (_historicalCoverageSnapshot.IsVerified
            && _historicalCoverageSnapshot.Entries.TryGetValue(canonicalId, out var coverage))
        {
            return $"成立日期与编制规则：待受信资料 · 本机最早保留点位：{FormatDate(coverage.StartDate)}（不等于成立日期）";
        }

        return "成立日期与编制规则：待受信资料；目录身份不推断成立日期、编制年限或编制规则。";
    }

    /// <summary>
    /// Keeps the four-step research rail factual and compact.  It describes only
    /// prerequisite coverage; a completed field/history step never substitutes
    /// for the independent source, model and formal-valuation acceptance gate.
    /// </summary>
    private static string BuildResearchEvidenceStageText(AutomaticAssessmentPlan assessmentPlan)
    {
        if (!assessmentPlan.IsModelRegistered)
        {
            return "待模型登记";
        }

        return (assessmentPlan.HasRequiredMetricCoverage, assessmentPlan.HasRequiredHistoricalCoverage) switch
        {
            (true, true) => "字段/历史已核验",
            (true, false) => "待补历史",
            (false, true) => "待补字段",
            _ => "待补字段/历史",
        };
    }

    /// <summary>
    /// Shows field-by-field evidence state for the selected model without
    /// exposing a metric value or treating coverage as a valuation result.
    /// </summary>
    private void RefreshSelectedIndexEvidenceMatrix(string canonicalId, AutomaticAssessmentPlan assessmentPlan)
    {
        var matrix = AssessmentEvidenceMatrixPlanner.Create(canonicalId, assessmentPlan, _metricCoverageSnapshot);
        SelectedIndexEvidenceMatrixSummary.Text = matrix.SummaryText;
        SelectedIndexEvidenceMatrixRows.ItemsSource = matrix.Rows;
        SelectedIndexEvidenceMatrixRows.Visibility = matrix.Rows.Count > 0
            ? Visibility.Visible
            : Visibility.Collapsed;
    }

    /// <summary>
    /// Keeps product mapping and constituent evidence visibly separate from
    /// model-field evidence. The matrix is count-only and cannot be mistaken
    /// for a fund recommendation or a formal valuation input.
    /// </summary>
    private void RefreshSelectedIndexResearchEvidenceMatrix(string canonicalId)
    {
        var matrix = ResearchEvidenceRequirementMatrixPlanner.Create(canonicalId, _researchEvidenceSnapshot, _candidateCollectionStatus);
        SelectedIndexResearchEvidenceMatrixSummary.Text = matrix.SummaryText;
        SelectedIndexResearchEvidenceMatrixRows.ItemsSource = matrix.Rows;
        SelectedIndexResearchEvidenceMatrixRows.Visibility = matrix.Rows.Count > 0
            ? Visibility.Visible
            : Visibility.Collapsed;
    }

    /// <summary>
    /// Produces a bounded local factual summary. This is intentionally not an AI model call:
    /// it has no network, provider, database, credential, valuation, or recommendation input.
    /// </summary>
    /// <summary>
    /// Returns a monitored price only when the independent status envelope and
    /// the receipt-bound market envelope agree on the same canonical identity.
    /// A retained historical point, a delayed status or an empty verified market
    /// projection can never be relabelled as today's monitored price.
    /// </summary>
    /// <summary>
    /// Compacts the per-index date line without changing the truth boundary:
    /// an updated state may name only its monitoring date; every other state
    /// is explicitly labelled as a target date plus its verified state.
    /// </summary>
    private static string BuildSelectedIndexMonitoringDateText(LocalCatalogEntry entry)
    {
        if (string.IsNullOrWhiteSpace(entry.MonitoringDateText) || entry.MonitoringDateText == "—")
        {
            return string.Empty;
        }

        return string.Equals(entry.MonitoringText, "已更新（监测）", StringComparison.Ordinal)
            ? $"监测日期：{entry.MonitoringDateText}"
            : $"目标日期：{entry.MonitoringDateText} · {entry.MonitoringText}";
    }
    /// <summary>
    /// Keeps operational monitoring context available on demand without turning
    /// the research headline into a verbose diagnostics panel. The text is
    /// built exclusively from the signed local status projection and the
    /// verified catalogue entry; it never includes a provider response,
    /// database path, receipt, credential or valuation result.
    /// </summary>
    private string BuildSelectedIndexMonitoringDetail(LocalCatalogEntry entry)
    {
        var dataDate = string.IsNullOrWhiteSpace(entry.MonitoringDateText) || entry.MonitoringDateText == "—"
            ? "待校验"
            : entry.MonitoringDateText;
        var parts = new List<string>
        {
            $"数据日期：{dataDate}",
            $"更新状态：{entry.MonitoringText}",
            $"状态说明：{entry.ReasonText}",
            $"来源状态：{entry.SourceText}",
        };
        if (_monitoringStatusSnapshot.IsVerified)
        {
            parts.Add(_monitoringStatusSnapshot.StatusUpdatedAtText);
        }

        return string.Join(Environment.NewLine, parts);
    }

    /// <summary>
    /// Projects an accepted same-day monitoring point as a compact quote.  A quote
    /// is never used as an assessment input here: it is strictly an identity-bound
    /// monitoring fact and is hidden or marked pending whenever its companion
    /// status projection does not pass the same-date consistency gate.
    /// </summary>
    private void UpdateSelectedIndexMarketQuote(string canonicalId)
    {
        try
        {
        if (NativeIdentityRestriction.IsRestricted(canonicalId))
        {
            SelectedIndexMonitoringMarket.Text = NativeIdentityRestriction.Label;
            SelectedIndexMarketChange.Text = SelectedIndexMarketDate.Text = "";
            return;
        }
        // Do not silently combine a current market envelope with an older
        // status envelope. The market point remains hidden until the next
        // controlled status projection confirms the same or a later date.
        if (MonitoringProjectionConsistency.HasNewerVerifiedMarketThanStatus(
                _monitoringStatusSnapshot,
                _monitoringMarketSnapshot,
                canonicalId))
        {
            SelectedIndexMonitoringMarket.Text = "较新点位待状态同步";
            SelectedIndexMarketChange.Text = string.Empty;
            SelectedIndexMarketDate.Text = string.Empty;
            return;
        }

        if (MonitoringProjectionConsistency.CanDisplayCurrentMarketPoint(
                _monitoringStatusSnapshot,
                _monitoringMarketSnapshot,
                canonicalId)
            && _monitoringMarketSnapshot.Entries.TryGetValue(canonicalId, out var point))
        {
            var sign = point.PercentChange > 0d ? "+" : string.Empty;
            SelectedIndexMonitoringMarket.Text = point.Close.ToString("N2");
            SelectedIndexMarketChange.Text = $"{sign}{point.PercentChange:N2}%";
            SelectedIndexMarketDate.Text = $"数据日期 {FormatDate(point.DataDate)}";
            return;
        }

        SelectedIndexMonitoringMarket.Text = _monitoringMarketSnapshot.IsVerified
            ? "尚无已验证点位"
            : "点位待校验";
        SelectedIndexMarketChange.Text = string.Empty;
        SelectedIndexMarketDate.Text = string.Empty;
        }
        finally
        {
            // The headline must follow the same accepted point or failure as
            // the underlying projection, including background refresh paths.
            UpdateFullDetailQuoteHeader(canonicalId);
        }
    }

    private string BuildProductMappingText(string canonicalId) =>
        _researchEvidenceSnapshot.IsVerified
        && _researchEvidenceSnapshot.ProductMappings.TryGetValue(canonicalId, out var coverage)
            ? $"已核验映射覆盖：场内 ETF {coverage.EtfCount:N0} 个、场外指数基金 {coverage.OffExchangeFundCount:N0} 个；数据日期：{coverage.AsOfDate[..4]}-{coverage.AsOfDate[4..6]}-{coverage.AsOfDate[6..]}。具体产品仍须在费用、规模、跟踪方式和证据日期齐全后展示。"
            : "尚无经本机完整性校验的代表产品映射；不作产品推荐。";

    private string BuildConstituentText(string canonicalId) =>
        _researchEvidenceSnapshot.IsVerified
        && _researchEvidenceSnapshot.Constituents.TryGetValue(canonicalId, out var coverage)
            ? $"已核验成分透视覆盖：{coverage.ConstituentCount:N0} 个成分、{coverage.IndustryCount:N0} 个行业；数据日期：{coverage.AsOfDate[..4]}-{coverage.AsOfDate[4..6]}-{coverage.AsOfDate[6..]}。权重和行业明细仍须单独通过展示证据门禁。"
            : "尚未提供可审计的成分股、权重和行业资料；不展示空白持仓图或推测性结构。";

    private string BuildConstituentOverviewText(string canonicalId) =>
        _researchEvidenceSnapshot.IsVerified
        && _researchEvidenceSnapshot.Constituents.TryGetValue(canonicalId, out var coverage)
            ? $"{coverage.ConstituentCount:N0} 个成分 · {coverage.IndustryCount:N0} 个行业"
            : "待受信清单";

    private AutomaticAssessmentPlan CreateAutomaticAssessmentPlan(
        LocalCatalogEntry entry,
        string? researchCategory = null,
        IndexResearchProfile? profile = null)
    {
        var category = researchCategory ?? VerifiedCatalogResearchTaxonomy.ResolveCategory(entry);
        var resolvedProfile = profile ?? IndexResearchProfileCatalog.For(entry.CanonicalId, category);
        return AutomaticAssessmentPlanner.Create(entry, resolvedProfile, category, _metricCoverageSnapshot, _historicalCoverageSnapshot);
    }

    private void UpdateLocalResearchBrief(
        LocalCatalogEntry entry,
        IndexResearchProfile profile,
        AutomaticAssessmentPlan assessmentPlan)
    {
        if (NativeIdentityRestriction.IsRestricted(entry.CanonicalId))
        {
            ShowIdentityRestrictedBrief(entry);
            return;
        }
        LocalResearchBriefTitle.Text = $"{entry.DisplayName} · 本地事实摘要";
        var historicalStatus = HistoricalResearchStatus(entry);
        var researchCategory = VerifiedCatalogResearchTaxonomy.ResolveCategory(entry);
        var runtimeMetricStatus = BuildRuntimeMetricObservationText(entry.CanonicalId).TrimEnd('。');
        LocalResearchBrief.Text = $"身份：{entry.CanonicalId}，研究分类：{researchCategory}。监测：{entry.MonitoringText}；{entry.ReasonText}。{runtimeMetricStatus}。自动模型：{assessmentPlan.ModelFamily}（{assessmentPlan.RoutingBasis}）。{historicalStatus}。正式估值、回测结果和投资结论均未生成。";
        UpdateLocalResearchAnswer(entry, profile, assessmentPlan, historicalStatus);
    }

    private string HistoricalResearchStatus(LocalCatalogEntry entry) => _historicalPriceSnapshot.IsVerified
            && _historicalPriceSnapshot.Series.TryGetValue(entry.CanonicalId, out var history)
            ? $"已保留 {history.RetainedPointCount:N0} 个交易日基础历史点位（图线采样 {history.Points.Count:N0} 点；截至 {history.EndDate[..4]}-{history.EndDate[4..6]}-{history.EndDate[6..]}，待来源与口径审计）"
            : _historicalCoverageSnapshot.IsVerified
                && _historicalCoverageSnapshot.Entries.TryGetValue(entry.CanonicalId, out var coverage)
                    ? $"已保留 {coverage.PointCount:N0} 个交易日基础历史点位（{coverage.StartDate[..4]}-{coverage.StartDate[4..6]}-{coverage.StartDate[6..]} 至 {coverage.EndDate[..4]}-{coverage.EndDate[4..6]}-{coverage.EndDate[6..]}，待来源与口径审计）"
                    : "尚无已验证的基础历史点位";

    private void UpdateLocalResearchAnswer(
        LocalCatalogEntry entry,
        IndexResearchProfile profile,
        AutomaticAssessmentPlan assessmentPlan,
        string historicalStatus)
    {
        var question = (LocalResearchQuestion.SelectedItem as ComboBoxItem)?.Tag as string ?? "facts";
        LocalResearchAnswer.Text = question switch
        {
            "assessment_method" => BuildAutomaticAssessmentMethodAnswer(entry, assessmentPlan),
            "valuation_gate" => $"正式估值仍未开放。{profile.GateText} 因此不会展示评分、历史分位、估值三线、回测或投资结论。",
            "boundary" => "当前不能把保留历史当作当日行情，也不能把监测状态或已认证的当日基础指标当作正式估值。PE/PB/DY 只有在本机完整性、回执与同日校验通过时才可作为“监测事实”说明；评分、分位、收益率、估值三线与买卖建议均不生成。",
            "next_steps" => $"先核验 {entry.DisplayName} 的来源许可、字段单位、目标交易日、PR/TR 口径与历史样本；这些门禁全部通过后，才可以进入正式估值模型评审。",
            "data_completeness" => BuildDataCompletenessAnswer(entry, assessmentPlan),
            "watchlist_comparison" => BuildWatchlistComparisonAnswer(),
            _ => $"可确认：{entry.DisplayName} 的身份为 {entry.CanonicalId}；监测状态为“{entry.MonitoringText}”，监测数据日期为 {entry.MonitoringDateText}。{BuildRuntimeMetricObservationText(entry.CanonicalId).TrimEnd('。')}。{historicalStatus}。",
        };
    }

    /// <summary>
    /// Explains an individual index's verified local evidence gaps. This is deliberately a
    /// checklist rather than a score: it never treats retained history, a monitoring state or
    /// a model registration as permission to infer a valuation, product recommendation or
    /// constituent composition.
    /// </summary>
    private string BuildDataCompletenessAnswer(LocalCatalogEntry entry, AutomaticAssessmentPlan assessmentPlan)
    {
        var productVerified = _researchEvidenceSnapshot.IsVerified
            && _researchEvidenceSnapshot.ProductMappings.ContainsKey(entry.CanonicalId);
        var constituentVerified = _researchEvidenceSnapshot.IsVerified
            && _researchEvidenceSnapshot.Constituents.ContainsKey(entry.CanonicalId);
        var historyVerified = assessmentPlan.HasRequiredHistoricalCoverage;
        var metricVerified = assessmentPlan.HasRequiredMetricCoverage;
        var requiredMetrics = assessmentPlan.RequiredMetrics
            .Where(metric => !string.IsNullOrWhiteSpace(metric))
            .Distinct(StringComparer.Ordinal)
            .OrderBy(metric => metric, StringComparer.CurrentCulture)
            .ToArray();
        LocalMetricCoverage? retainedCoverage = null;
        if (_metricCoverageSnapshot.IsVerified
            && _metricCoverageSnapshot.Entries.TryGetValue(entry.CanonicalId, out var coverage))
        {
            retainedCoverage = coverage;
        }
        var retainedMetrics = retainedCoverage?.FieldNames
            .Where(metric => !string.IsNullOrWhiteSpace(metric))
            .Distinct(StringComparer.Ordinal)
            .OrderBy(metric => metric, StringComparer.CurrentCulture)
            .ToArray()
            ?? Array.Empty<string>();
        var missingRetainedMetrics = requiredMetrics
            .Except(retainedMetrics, StringComparer.Ordinal)
            .ToArray();
        var gaps = new List<string>();
        var monitoringVerified = string.Equals(entry.MonitoringText, "已更新（监测）", StringComparison.Ordinal);

        if (!monitoringVerified)
        {
            gaps.Add("收盘后监测、同日回执与上一有效数据链路尚未完成");
        }
        if (!assessmentPlan.IsModelRegistered)
        {
            gaps.Add("专属评估模型尚未登记");
        }
        if (!metricVerified)
        {
            gaps.Add("专属字段的来源、单位及 PR/TR 口径尚未全部核验");
        }
        if (!historyVerified)
        {
            gaps.Add("同口径基础历史样本尚未达到模型要求");
        }
        if (!productVerified)
        {
            gaps.Add("代表场内 ETF 与场外指数基金映射证据尚未完整核验");
        }
        if (!constituentVerified)
        {
            gaps.Add("成分、权重和行业透视证据尚未完整核验");
        }

        var productState = productVerified ? "代表产品映射已核验" : "代表产品映射待证据";
        var constituentState = constituentVerified ? "成分透视已核验" : "成分透视待证据";
        var requiredMetricText = requiredMetrics.Length == 0 ? "该模型的必需字段待登记" : string.Join("、", requiredMetrics);
        var retainedMetricText = retainedMetrics.Length == 0
            ? "本机尚无可核验的保留字段"
            : retainedCoverage?.HasVerifiedDefinitionEvidence is true
                ? $"已核验：{string.Join("、", retainedMetrics)}"
                : $"仅保留待审计：{string.Join("、", retainedMetrics)}";
        var missingMetricText = missingRetainedMetrics.Length == 0
            ? "模型字段名已保留，仍需逐字段核验定义、单位、PR/TR 与来源回执"
            : $"尚无保留字段：{string.Join("、", missingRetainedMetrics)}";
        var gapText = gaps.Count == 0
            ? "基础资料已进入逐项复核，但来源许可、日更回执、PIT 与正式估值门禁仍须单独关闭"
            : string.Join("；", gaps);
        return $"{entry.DisplayName} 当前监测状态为“{entry.MonitoringText}”；监测门禁：{(monitoringVerified ? "当日监测与回执已核验，仅限监测层" : "待完成受控收盘后监测与回执校验")}。{BuildRuntimeMetricObservationText(entry.CanonicalId)}。模型：{assessmentPlan.ModelFamily}；该模型要求：{requiredMetricText}；本机字段：{retainedMetricText}；{missingMetricText}；字段口径：{(metricVerified ? "已核验" : "待补齐")}；历史：{(historyVerified ? "达到模型最低样本" : "待补齐")}；{productState}；{constituentState}。当前缺口：{gapText}。本回答不把目录覆盖推断为海外、商品、债券或现金类别已接入；这些类别也必须先有独立身份、来源和模型证据。正式估值、评分、分位、回测与投资结论仍不生成。";
    }

    /// <summary>
    /// Gives the local assistant a factual, non-ranking comparison of the user's own watchlist.
    /// It intentionally aggregates only data already visible in the verified catalogue and never
    /// derives a valuation, expected return, product recommendation, or trading instruction.
    /// </summary>
    private string BuildWatchlistComparisonAnswer()
    {
        var entries = _verifiedCatalogEntries
            .Where(entry => _watchlist.Contains(entry.CanonicalId))
            .OrderBy(entry => entry.CanonicalId, StringComparer.Ordinal)
            .ToArray();
        if (entries.Length == 0)
        {
            return "当前自选清单为空。加入已验证目录中的指数后，系统只可对照身份、研究分类、监测状态和基础历史覆盖，不会给出排名或投资建议。";
        }

        var categorySummary = entries
            .Select(VerifiedCatalogResearchTaxonomy.ResolveCategory)
            .GroupBy(category => category, StringComparer.Ordinal)
            .OrderBy(group => group.Key, StringComparer.CurrentCulture)
            .Select(group => $"{group.Key} {group.Count()} 个");
        var monitoringSummary = entries
            .Select(NativeIdentityRestriction.Present)
            .GroupBy(item => item.MonitoringText, StringComparer.CurrentCulture)
            .OrderBy(group => group.Key, StringComparer.CurrentCulture)
            .Select(group => $"{group.Key} {group.Count()} 个");
        var historyCount = entries.Count(item => _historicalPriceSnapshot.IsVerified
            ? _historicalPriceSnapshot.Series.ContainsKey(item.CanonicalId)
            : _historicalCoverageSnapshot.IsVerified && _historicalCoverageSnapshot.Entries.ContainsKey(item.CanonicalId));
        return $"本机自选共 {entries.Length:N0} 个目录身份。研究分类：{string.Join("；", categorySummary)}。"
            + $"监测状态：{string.Join("；", monitoringSummary)}。基础历史已保留：{historyCount:N0} 个。"
            + "该对照不比较估值高低、预期收益、产品成本或买卖时点；正式估值与回测仍须逐指数满足独立门禁。";
    }

    private static string BuildAutomaticAssessmentMethodAnswer(
        LocalCatalogEntry entry,
        AutomaticAssessmentPlan assessmentPlan)
    {
        if (!assessmentPlan.IsModelRegistered)
        {
            return "该身份未完成可审计的模型登记，因此系统不会回退套用其他指数的公式。";
        }

        var valuationMetrics = assessmentPlan.EvaluationComponents
            .Where(component => component.Role == "valuation")
            .Select(component => component.Metric)
            .DefaultIfEmpty("尚未登记定量结构");
        var contextMetrics = assessmentPlan.EvaluationComponents
            .Where(component => component.Role == "context")
            .Select(component => component.Metric)
            .DefaultIfEmpty("无");
        return $"{entry.DisplayName} 使用“{assessmentPlan.ModelFamily}”，路由依据为“{assessmentPlan.RoutingBasis}”。"
            + $"估值位置指标：{string.Join("、", valuationMetrics)}；质量/周期核验：{string.Join("、", contextMetrics)}。"
            + $"当前状态：{assessmentPlan.AssessmentState}。";
    }

    private void LocalResearchQuestion_SelectionChanged(object sender, SelectionChangedEventArgs args)
    {
        if (string.IsNullOrWhiteSpace(_selectedCanonicalId))
        {
            return;
        }

        var entry = _verifiedCatalogEntries.FirstOrDefault(candidate =>
            string.Equals(candidate.CanonicalId, _selectedCanonicalId, StringComparison.Ordinal));
        if (entry is not null)
        {
            var category = VerifiedCatalogResearchTaxonomy.ResolveCategory(entry);
            var profile = IndexResearchProfileCatalog.For(entry.CanonicalId, category);
            UpdateLocalResearchBrief(entry, profile, CreateAutomaticAssessmentPlan(entry, category, profile));
        }
    }

    private void AskLocalResearchQuestionButton_Click(object sender, RoutedEventArgs args)
    {
        if (string.IsNullOrWhiteSpace(_selectedCanonicalId))
        {
            LocalResearchAnswer.Text = "请先从已验证目录选择指数；本地研究助手不会基于未核验身份生成答复。";
            return;
        }

        var topic = LocalResearchQuestionRouter.ResolveTopic(LocalResearchQuestionInput.Text);
        var matched = LocalResearchQuestion.Items
            .OfType<ComboBoxItem>()
            .FirstOrDefault(item => string.Equals(item.Tag as string, topic, StringComparison.Ordinal));
        if (matched is not null)
        {
            LocalResearchQuestion.SelectedItem = matched;
        }

        var entry = _verifiedCatalogEntries.FirstOrDefault(candidate =>
            string.Equals(candidate.CanonicalId, _selectedCanonicalId, StringComparison.Ordinal));
        if (entry is not null)
        {
            var category = VerifiedCatalogResearchTaxonomy.ResolveCategory(entry);
            var profile = IndexResearchProfileCatalog.For(entry.CanonicalId, category);
            UpdateLocalResearchBrief(entry, profile, CreateAutomaticAssessmentPlan(entry, category, profile));
        }
    }

    private void RefreshLocalResearchBriefButton_Click(object sender, RoutedEventArgs args)
    {
        if (string.IsNullOrWhiteSpace(_selectedCanonicalId))
        {
            LocalResearchBriefTitle.Text = "请选择已验证目录中的指数";
            LocalResearchBrief.Text = "本地研究助手只解释当前已验证的身份、历史和监测状态；不读取外部服务，也不生成投资建议。";
            LocalResearchAnswer.Text = "选择目录中的指数后，将根据已校验本机事实生成答复。";
            return;
        }

        var entry = _verifiedCatalogEntries.FirstOrDefault(candidate =>
            string.Equals(candidate.CanonicalId, _selectedCanonicalId, StringComparison.Ordinal));
        if (entry is not null)
        {
            var category = VerifiedCatalogResearchTaxonomy.ResolveCategory(entry);
            var profile = IndexResearchProfileCatalog.For(entry.CanonicalId, category);
            UpdateLocalResearchBrief(entry, profile, CreateAutomaticAssessmentPlan(entry, category, profile));
        }
    }

    private async void ShowLocalResearchBriefDialog_Click(object sender, RoutedEventArgs e)
    {
        var content = new StackPanel { Spacing = 10 };
        content.Children.Add(new TextBlock
        {
            Text = LocalResearchBriefTitle.Text,
            FontWeight = Microsoft.UI.Text.FontWeights.SemiBold,
            Foreground = new SolidColorBrush(Windows.UI.Color.FromArgb(255, 241, 243, 245)),
        });
        content.Children.Add(new TextBlock
        {
            Text = LocalResearchBrief.Text,
            TextWrapping = TextWrapping.Wrap,
            Foreground = new SolidColorBrush(Windows.UI.Color.FromArgb(255, 136, 146, 160)),
        });
        content.Children.Add(new TextBlock
        {
            Text = LocalResearchAnswer.Text,
            TextWrapping = TextWrapping.Wrap,
            Foreground = new SolidColorBrush(Windows.UI.Color.FromArgb(255, 136, 146, 160)),
        });

        var dialog = new ContentDialog
        {
            Title = "本地研究摘要",
            PrimaryButtonText = "关闭",
            DefaultButton = ContentDialogButton.Primary,
            XamlRoot = XamlRoot,
            Content = new ScrollViewer { MaxHeight = 520, Content = content },
        };
        await dialog.ShowAsync();
    }
    private void WatchlistButton_Click(object sender, RoutedEventArgs args)
    {
        if (string.IsNullOrWhiteSpace(_selectedCanonicalId))
        {
            return;
        }

        var shouldInclude = !_watchlist.Contains(_selectedCanonicalId);
        if (_localWatchlistService.SetMembership(_selectedCanonicalId, shouldInclude, AllowedCanonicalIds()))
        {
            _watchlist = _localWatchlistService.Read(AllowedCanonicalIds());
            UpdateWatchlistControls();
            RefreshWatchlistPanel();
            return;
        }

        SelectedIndexWatchlistStatus.Text = "本机自选设置未保存";
    }

    private IReadOnlySet<string> AllowedCanonicalIds() =>
        _verifiedCatalogEntries.Select(entry => entry.CanonicalId).ToHashSet(StringComparer.Ordinal);

    private void UpdateWatchlistControls()
    {
        var isInWatchlist = !string.IsNullOrWhiteSpace(_selectedCanonicalId) && _watchlist.Contains(_selectedCanonicalId);
        WatchlistButton.Content = isInWatchlist ? "移出自选" : "加入自选";
        SelectedIndexWatchlistStatus.Text = isInWatchlist ? "已加入本机自选" : "未加入自选";
    }

    private void RefreshWatchlistPanel()
    {
        var entries = _verifiedCatalogEntries
            .Where(entry => _watchlist.Contains(entry.CanonicalId))
            .OrderBy(entry => entry.DisplayName, StringComparer.CurrentCulture)
            .ToArray();
        WatchlistSummary.Text = entries.Length == 0 ? "暂无自选指数" : $"已加入 {entries.Length:N0} 个本机自选指数";
        WatchlistResearchSummary.Text = BuildWatchlistResearchSummary(entries);
        WatchlistEmptyState.Visibility = entries.Length == 0 ? Visibility.Visible : Visibility.Collapsed;
        WatchlistList.ItemsSource = entries.Select(ToCatalogBrowseRow).ToArray();
        WatchlistList.Visibility = entries.Length == 0 ? Visibility.Collapsed : Visibility.Visible;
    }

    /// <summary>
    /// A bounded comparison of local watchlist facts.  It intentionally aggregates only the
    /// verified identity projection and monitoring state already shown in the UI; it has no
    /// market values, valuation inputs, source records, investment ranking, or recommendation.
    /// </summary>
    private static string BuildWatchlistResearchSummary(IReadOnlyCollection<LocalCatalogEntry> entries)
    {
        if (entries.Count == 0)
        {
            return "加入目录中的指数后，可在本机比较身份、分类、监测日期与正式估值门禁。";
        }

        var statusSummary = entries
            .Select(NativeIdentityRestriction.Present)
            .GroupBy(entry => entry.MonitoringText, StringComparer.CurrentCulture)
            .OrderBy(group => group.Key, StringComparer.CurrentCulture)
            .Select(group => $"{group.Key} {group.Count()}");
        var dates = entries
            .Select(NativeIdentityRestriction.Present)
            .Select(entry => entry.MonitoringDateText)
            .Where(date => !string.Equals(date, "—", StringComparison.Ordinal))
            .Distinct(StringComparer.Ordinal)
            .OrderBy(date => date, StringComparer.Ordinal)
            .ToArray();
        var dateSummary = dates.Length == 0
            ? "监测日期待校验"
            : $"监测日期：{string.Join("、", dates)}";
        return $"本机对照：{dateSummary}；状态分布：{string.Join("，", statusSummary)}。正式估值、评分、分位、回测与投资结论均未开放。";
    }

    private void UpdateHistoricalPoints(string canonicalId, bool backgroundRefresh = false)
    {
        if (NativeIdentityRestriction.IsRestricted(canonicalId))
        {
            ClearIdentityRestrictedHistory();
            return;
        }
        DailyResearch.RestoreIdentityContent();
        var entry = _verifiedCatalogEntries.FirstOrDefault(item => item.CanonicalId == canonicalId);
        DailyResearch.SetAssessmentPlan(entry is null ? null : CreateAutomaticAssessmentPlan(entry));
        DailyResearch.LoadIndex(canonicalId, backgroundRefresh: backgroundRefresh);
        if (!_historicalPriceSnapshot.IsVerified || !_historicalPriceSnapshot.Series.TryGetValue(canonicalId, out var series))
        {
            _activeHistoricalSeries = null;
            _historyViewStartIndex = 0;
            _historyViewEndIndex = -1;
            _historyCrosshairLine = null;
            _historyCrosshairPoint = null;
            _historyHoverLabel = null;
            _fullHistoryViewStartIndex = 0;
            _fullHistoryViewEndIndex = -1;
            _fullHistoryCrosshairLine = null;
            _fullHistoryCrosshairPoint = null;
            _fullHistoryHoverLabel = null;
            HistoryPlotCanvas.Children.Clear();
            OverviewHistoryPlotCanvas.Children.Clear();
            FullDetailHistoryPlotCanvas.Children.Clear();
            HistoryPlotReadout.Text = "未获得可展示的历史交易日点位";
            OverviewHistoricalLatestPoint.Text = "待本机校验";
            OverviewHistoricalStatus.Text = "基础历史待校验";
            OverviewHistoricalRange.Text = "尚无可展示记录";
            OverviewHistorySurface.Visibility = Visibility.Collapsed;
            FullDetailHistoryReadout.Text = "未获得可展示的历史交易日点位";
            LocalHistoricalCoverage? coverage = null;
            if (_historicalCoverageSnapshot.IsVerified)
            {
                _historicalCoverageSnapshot.Entries.TryGetValue(canonicalId, out coverage);
            }
            var hasCoverage = coverage is not null;
            HistoricalPointsStatus.Text = hasCoverage ? "基础历史已保留，待来源与口径审计" : "基础历史点位尚未提供可验证记录";
            HistoricalPointsRange.Text = hasCoverage
                ? $"历史覆盖：{coverage!.StartDate} 至 {coverage.EndDate} · {coverage.PointCount:N0} 个交易日点位"
                : "当前只保留身份与监测状态；不会用空数据绘制图形。";
            HistoricalLatestPoint.Text = hasCoverage ? "图线：待该指数通过逐条来源与口径审计" : "末条基础点位：待校验";
            HistoryPlotCaption.Text = "基础数据历史点位（当前不可用）";
            HistoryPlotSurface.Visibility = Visibility.Collapsed;
            HistoricalPointsNotice.Text = hasCoverage
                ? "已显示本地历史覆盖范围；未展示未审计点位、正式估值、分位、评分或投资结论。"
                : "正式估值、分位、评分和投资结论保持关闭。";
            return;
        }

        _activeHistoricalSeries = series;
        _historyViewStartIndex = 0;
        _historyViewEndIndex = series.Points.Count - 1;
        _fullHistoryViewStartIndex = 0;
        _fullHistoryViewEndIndex = series.Points.Count - 1;
        _fullHistoryCrosshairLine = null;
        _fullHistoryCrosshairPoint = null;
        _fullHistoryHoverLabel = null;
        var latestPoint = series.Points[^1];
        HistoricalPointsStatus.Text = "历史点位已保留，待来源与口径审计";
        HistoricalPointsRange.Text = $"历史区间：{series.StartDate} 至 {series.EndDate} · {series.RetainedPointCount:N0} 个已保留交易日点位（图线采样 {series.Points.Count:N0} 点）";
        HistoricalLatestPoint.Text = $"末条基础点位：{latestPoint.Close:N2} · {latestPoint.Date[..4]}-{latestPoint.Date[4..6]}-{latestPoint.Date[6..]}（待审计）";
        HistoryPlotCaption.Text = $"历史指数点位（基础数据 · {series.RetainedPointCount:N0} 个已保留交易日点位；图线按需采样）";
        HistoryPlotReadout.Text = $"末条记录 · {FormatDate(latestPoint.Date)} · 指数点位 {latestPoint.Close:N2}";
        HistoryPlotSurface.Visibility = Visibility.Visible;
        HistoricalPointsNotice.Text = "历史数据只作基础记录展示，待来源与口径审计；不显示正式估值、分位、评分或投资结论。";
        OverviewHistoricalLatestPoint.Text = latestPoint.Close.ToString("N2");
        OverviewHistoricalStatus.Text = $"基础历史 · {FormatDate(latestPoint.Date)} · 待审计";
        OverviewHistoricalRange.Text = $"{FormatDate(series.StartDate)} — {FormatDate(series.EndDate)} · {series.RetainedPointCount:N0} 个点位";
        OverviewHistorySurface.Visibility = Visibility.Visible;
        FullDetailHistoryReadout.Text = $"末条记录 · {FormatDate(latestPoint.Date)} · 指数点位 {latestPoint.Close:N2}（基础历史 · 待审计）";
        DrawHistoricalPriceSeries();
        DrawOverviewHistoricalPriceSeries();
        DrawFullDetailHistoricalPriceSeries();
    }

    private void HistoryPlotCanvas_SizeChanged(object sender, SizeChangedEventArgs args) => DrawHistoricalPriceSeries();

    private void OverviewHistoryPlotCanvas_SizeChanged(object sender, SizeChangedEventArgs args) => DrawOverviewHistoricalPriceSeries();

    private void FullDetailHistoryPlotCanvas_SizeChanged(object sender, SizeChangedEventArgs args) => DrawFullDetailHistoricalPriceSeries();

    /// <summary>
    /// Draws a compact, down-sampled historical price line. The visible high/low labels and
    /// pointer readout are factual index-point observations from this retained series only;
    /// they are not valuation bands, percentiles, current quotes, or investment signals.
    /// </summary>
    private void DrawHistoricalPriceSeries() => DrawHistorySeries(HistoryPlotCanvas, 360, 1.5, useHistoryWindow: true);

    private void DrawOverviewHistoricalPriceSeries() => DrawHistorySeries(OverviewHistoryPlotCanvas, 150, 2);

    private void DrawFullDetailHistoricalPriceSeries() => DrawHistorySeries(FullDetailHistoryPlotCanvas, 260, 1.5, useFullDetailWindow: true);

    private void DrawHistorySeries(
        Canvas canvas,
        int maximumSamples,
        double strokeThickness,
        bool useHistoryWindow = false,
        bool useFullDetailWindow = false)
    {
        canvas.Children.Clear();
        var series = _activeHistoricalSeries;
        if (series is null || canvas.ActualWidth < 32 || canvas.ActualHeight < 32)
        {
            return;
        }

        var (startIndex, endIndex) = useHistoryWindow
            ? GetHistoryViewBounds(series)
            : useFullDetailWindow
                ? GetFullHistoryViewBounds(series)
                : (0, series.Points.Count - 1);
        var visiblePoints = series.Points.Skip(startIndex).Take(endIndex - startIndex + 1).ToArray();
        var samples = Downsample(visiblePoints, maximumSamples);
        var minimum = visiblePoints.Min(point => point.Close);
        var maximum = visiblePoints.Max(point => point.Close);
        var range = Math.Max(maximum - minimum, Math.Max(maximum * 0.02, 0.01));
        // Reserve the lower edge for dates from this same retained series. These labels
        // explain time coverage only; they are not valuation bands or trading signals.
        var horizontalPadding = 12d;
        var topPadding = 34d;
        var bottomPadding = 30d;
        var width = canvas.ActualWidth - 2 * horizontalPadding;
        var height = canvas.ActualHeight - topPadding - bottomPadding;
        if (width <= 0 || height <= 0)
        {
            return;
        }

        var line = new Polyline
        {
            Stroke = (Brush)Application.Current.Resources["GuanlanInfoBrush"],
            StrokeThickness = strokeThickness,
            StrokeLineJoin = PenLineJoin.Round,
        };
        var lastPoint = new Point();
        for (var index = 0; index < samples.Count; index++)
        {
            var x = horizontalPadding + width * index / Math.Max(samples.Count - 1, 1);
            var y = topPadding + height * (1 - (samples[index].Close - minimum) / range);
            lastPoint = new Point(x, y);
            line.Points.Add(lastPoint);
        }

        canvas.Children.Add(line);

        var endpoint = new Ellipse
        {
            Width = 7,
            Height = 7,
            Fill = (Brush)Application.Current.Resources["GuanlanInfoBrush"],
            Stroke = (Brush)Application.Current.Resources["GuanlanPrimaryTextBrush"],
            StrokeThickness = 1,
        };
        Canvas.SetLeft(endpoint, lastPoint.X - endpoint.Width / 2);
        Canvas.SetTop(endpoint, lastPoint.Y - endpoint.Height / 2);
        canvas.Children.Add(endpoint);

        AddHistoryDateTicks(canvas, visiblePoints, horizontalPadding, width, topPadding + height);
        AddHistoryValueLabel(canvas, $"最高 {maximum:N2}", 8d);
        AddHistoryValueLabel(canvas, $"最低 {minimum:N2}", 24d);

        if (useHistoryWindow)
        {
            _historyCrosshairLine = null;
            _historyCrosshairPoint = null;
            _historyHoverLabel = null;
            HistoryPlotCaption.Text = $"可视区间：{FormatDate(visiblePoints[0].Date)} — {FormatDate(visiblePoints[^1].Date)} · {visiblePoints.Length:N0} 个交易日点位 · 滚轮缩放，悬停查看日期与点位";
        }
        else if (useFullDetailWindow)
        {
            _fullHistoryCrosshairLine = null;
            _fullHistoryCrosshairPoint = null;
            _fullHistoryHoverLabel = null;
        }
    }

    /// <summary>
    /// Adds chronological ticks from the retained series itself.  At a wide range it labels each
    /// visible year; when the user zooms in it preserves room for the detailed labels instead of
    /// drawing an unreadable wall of dates.
    /// </summary>
    private static void AddHistoryDateTicks(
        Canvas canvas,
        IReadOnlyList<LocalHistoricalPricePoint> points,
        double horizontalPadding,
        double plotWidth,
        double baseline)
    {
        if (points.Count == 0)
        {
            return;
        }

        var yearStarts = points
            .Select((point, index) => new { Point = point, Index = index })
            .Where(item => item.Index == 0 || !string.Equals(item.Point.Date[..4], points[item.Index - 1].Date[..4], StringComparison.Ordinal))
            .ToArray();
        // Four-digit year labels remain legible at roughly 40 effective pixels on the desktop
        // research canvas. This intentionally keeps a full 20+ year view on annual ticks rather
        // than prematurely collapsing it to every second year.
        var maximumLabels = Math.Max(2, (int)Math.Floor(plotWidth / 40d));
        var stride = yearStarts.Length <= maximumLabels
            ? 1
            : (int)Math.Ceiling((yearStarts.Length - 2d) / Math.Max(maximumLabels - 2, 1));
        var primaryBrush = (Brush)Application.Current.Resources["GuanlanSecondaryTextBrush"];
        var tickBrush = (Brush)Application.Current.Resources["GuanlanBorderBrush"];

        for (var tickIndex = 0; tickIndex < yearStarts.Length; tickIndex++)
        {
            var isEndpoint = tickIndex == 0 || tickIndex == yearStarts.Length - 1;
            if (!isEndpoint && tickIndex % stride != 0)
            {
                continue;
            }

            var item = yearStarts[tickIndex];
            var x = horizontalPadding + plotWidth * item.Index / Math.Max(points.Count - 1, 1);
            var tick = new Line
            {
                X1 = x,
                X2 = x,
                Y1 = baseline,
                Y2 = baseline + 5,
                Stroke = tickBrush,
                StrokeThickness = 1,
                IsHitTestVisible = false,
            };
            canvas.Children.Add(tick);

            var label = new TextBlock
            {
                Text = item.Point.Date[..4],
                FontSize = 12,
                Foreground = primaryBrush,
                IsHitTestVisible = false,
            };
            Canvas.SetTop(label, Math.Min(baseline + 7, Math.Max(canvas.ActualHeight - 20, 0)));
            Canvas.SetLeft(label, Math.Clamp(x - 15, horizontalPadding, Math.Max(canvas.ActualWidth - 34, horizontalPadding)));
            canvas.Children.Add(label);
        }
    }

    private static void AddHistoryValueLabel(Canvas canvas, string text, double top)
    {
        var label = new TextBlock
        {
            Text = text,
            FontSize = 12,
            Foreground = (Brush)Application.Current.Resources["GuanlanSecondaryTextBrush"],
        };
        Canvas.SetTop(label, top);
        Canvas.SetLeft(label, Math.Max(canvas.ActualWidth - 104, 12));
        canvas.Children.Add(label);
    }

    private void HistoryPlotCanvas_PointerMoved(object sender, PointerRoutedEventArgs args)
    {
        var series = _activeHistoricalSeries;
        if (series is null || series.Points.Count == 0 || HistoryPlotCanvas.ActualWidth <= 24)
        {
            return;
        }

        var (startIndex, endIndex) = GetHistoryViewBounds(series);
        var visiblePoints = series.Points.Skip(startIndex).Take(endIndex - startIndex + 1).ToArray();
        const double horizontalPadding = 12d;
        const double topPadding = 34d;
        const double bottomPadding = 30d;
        var position = args.GetCurrentPoint(HistoryPlotCanvas).Position;
        var plotWidth = Math.Max(HistoryPlotCanvas.ActualWidth - 2 * horizontalPadding, 1d);
        var progress = Math.Clamp((position.X - horizontalPadding) / plotWidth, 0d, 1d);
        var pointIndex = startIndex + (int)Math.Round(progress * (endIndex - startIndex));
        var point = series.Points[pointIndex];
        HistoryPlotReadout.Text = $"历史交易日 · {FormatDate(point.Date)} · 指数点位 {point.Close:N2}";
        var minimum = visiblePoints.Min(item => item.Close);
        var maximum = visiblePoints.Max(item => item.Close);
        var range = Math.Max(maximum - minimum, Math.Max(maximum * 0.02, 0.01));
        var plotHeight = Math.Max(HistoryPlotCanvas.ActualHeight - topPadding - bottomPadding, 1d);
        var x = horizontalPadding + plotWidth * (pointIndex - startIndex) / Math.Max(endIndex - startIndex, 1);
        var y = topPadding + plotHeight * (1 - (point.Close - minimum) / range);
        ShowHistoryCrosshair(x, y, topPadding, plotHeight, point);
    }

    private void HistoryPlotCanvas_PointerExited(object sender, PointerRoutedEventArgs args)
    {
        if (_historyCrosshairLine is not null) _historyCrosshairLine.Visibility = Visibility.Collapsed;
        if (_historyCrosshairPoint is not null) _historyCrosshairPoint.Visibility = Visibility.Collapsed;
        if (_historyHoverLabel is not null) _historyHoverLabel.Visibility = Visibility.Collapsed;
        if (_activeHistoricalSeries is { Points.Count: > 0 } series)
        {
            var latest = series.Points[^1];
            HistoryPlotReadout.Text = $"末条记录 · {FormatDate(latest.Date)} · 指数点位 {latest.Close:N2}";
        }
    }

    private void HistoryPlotCanvas_PointerWheelChanged(object sender, PointerRoutedEventArgs args)
    {
        var series = _activeHistoricalSeries;
        if (series is null || series.Points.Count < 2)
        {
            return;
        }

        var (startIndex, endIndex) = GetHistoryViewBounds(series);
        var currentSpan = endIndex - startIndex + 1;
        var delta = args.GetCurrentPoint(HistoryPlotCanvas).Properties.MouseWheelDelta;
        var targetSpan = delta > 0
            ? (int)Math.Floor(currentSpan * 0.72d)
            : (int)Math.Ceiling(currentSpan / 0.72d);
        targetSpan = Math.Clamp(targetSpan, Math.Min(20, series.Points.Count), series.Points.Count);
        if (targetSpan == currentSpan)
        {
            return;
        }

        const double horizontalPadding = 12d;
        var position = args.GetCurrentPoint(HistoryPlotCanvas).Position;
        var plotWidth = Math.Max(HistoryPlotCanvas.ActualWidth - 2 * horizontalPadding, 1d);
        var cursorProgress = Math.Clamp((position.X - horizontalPadding) / plotWidth, 0d, 1d);
        var focusedIndex = startIndex + (int)Math.Round(cursorProgress * (currentSpan - 1));
        var newStart = focusedIndex - (int)Math.Round(cursorProgress * (targetSpan - 1));
        newStart = Math.Clamp(newStart, 0, series.Points.Count - targetSpan);
        _historyViewStartIndex = newStart;
        _historyViewEndIndex = newStart + targetSpan - 1;
        args.Handled = true;
        DrawHistoricalPriceSeries();
        HistoryPlotCanvas_PointerMoved(sender, args);
    }

    private void FullDetailHistoryPlotCanvas_PointerMoved(object sender, PointerRoutedEventArgs args)
    {
        var series = _activeHistoricalSeries;
        if (series is null || series.Points.Count == 0 || FullDetailHistoryPlotCanvas.ActualWidth <= 24)
        {
            return;
        }

        var (startIndex, endIndex) = GetFullHistoryViewBounds(series);
        var visiblePoints = series.Points.Skip(startIndex).Take(endIndex - startIndex + 1).ToArray();
        const double horizontalPadding = 12d;
        const double topPadding = 34d;
        const double bottomPadding = 30d;
        var position = args.GetCurrentPoint(FullDetailHistoryPlotCanvas).Position;
        var plotWidth = Math.Max(FullDetailHistoryPlotCanvas.ActualWidth - 2 * horizontalPadding, 1d);
        var progress = Math.Clamp((position.X - horizontalPadding) / plotWidth, 0d, 1d);
        var pointIndex = startIndex + (int)Math.Round(progress * (endIndex - startIndex));
        var point = series.Points[pointIndex];
        FullDetailHistoryReadout.Text = $"历史交易日 · {FormatDate(point.Date)} · 指数点位 {point.Close:N2}";
        var minimum = visiblePoints.Min(item => item.Close);
        var maximum = visiblePoints.Max(item => item.Close);
        var range = Math.Max(maximum - minimum, Math.Max(maximum * 0.02, 0.01));
        var plotHeight = Math.Max(FullDetailHistoryPlotCanvas.ActualHeight - topPadding - bottomPadding, 1d);
        var x = horizontalPadding + plotWidth * (pointIndex - startIndex) / Math.Max(endIndex - startIndex, 1);
        var y = topPadding + plotHeight * (1 - (point.Close - minimum) / range);
        ShowFullDetailHistoryCrosshair(x, y, topPadding, plotHeight, point);
    }

    private void FullDetailHistoryPlotCanvas_PointerExited(object sender, PointerRoutedEventArgs args)
    {
        if (_fullHistoryCrosshairLine is not null) _fullHistoryCrosshairLine.Visibility = Visibility.Collapsed;
        if (_fullHistoryCrosshairPoint is not null) _fullHistoryCrosshairPoint.Visibility = Visibility.Collapsed;
        if (_fullHistoryHoverLabel is not null) _fullHistoryHoverLabel.Visibility = Visibility.Collapsed;
        if (_activeHistoricalSeries is { Points.Count: > 0 } series)
        {
            var latest = series.Points[^1];
            FullDetailHistoryReadout.Text = $"末条记录 · {FormatDate(latest.Date)} · 指数点位 {latest.Close:N2}（基础历史 · 待审计）";
        }
    }

    private void FullDetailHistoryPlotCanvas_PointerWheelChanged(object sender, PointerRoutedEventArgs args)
    {
        var series = _activeHistoricalSeries;
        if (series is null || series.Points.Count < 2)
        {
            return;
        }

        var (startIndex, endIndex) = GetFullHistoryViewBounds(series);
        var currentSpan = endIndex - startIndex + 1;
        var delta = args.GetCurrentPoint(FullDetailHistoryPlotCanvas).Properties.MouseWheelDelta;
        var targetSpan = delta > 0
            ? (int)Math.Floor(currentSpan * 0.72d)
            : (int)Math.Ceiling(currentSpan / 0.72d);
        targetSpan = Math.Clamp(targetSpan, Math.Min(20, series.Points.Count), series.Points.Count);
        if (targetSpan == currentSpan)
        {
            return;
        }

        const double horizontalPadding = 12d;
        var position = args.GetCurrentPoint(FullDetailHistoryPlotCanvas).Position;
        var plotWidth = Math.Max(FullDetailHistoryPlotCanvas.ActualWidth - 2 * horizontalPadding, 1d);
        var cursorProgress = Math.Clamp((position.X - horizontalPadding) / plotWidth, 0d, 1d);
        var focusedIndex = startIndex + (int)Math.Round(cursorProgress * (currentSpan - 1));
        var newStart = focusedIndex - (int)Math.Round(cursorProgress * (targetSpan - 1));
        newStart = Math.Clamp(newStart, 0, series.Points.Count - targetSpan);
        _fullHistoryViewStartIndex = newStart;
        _fullHistoryViewEndIndex = newStart + targetSpan - 1;
        args.Handled = true;
        DrawFullDetailHistoricalPriceSeries();
        FullDetailHistoryPlotCanvas_PointerMoved(sender, args);
    }

    private (int Start, int End) GetHistoryViewBounds(LocalHistoricalPriceSeries series)
    {
        if (_historyViewEndIndex < 0 || _historyViewEndIndex >= series.Points.Count || _historyViewStartIndex < 0 || _historyViewStartIndex >= _historyViewEndIndex)
        {
            _historyViewStartIndex = 0;
            _historyViewEndIndex = series.Points.Count - 1;
        }

        return (_historyViewStartIndex, _historyViewEndIndex);
    }

    private (int Start, int End) GetFullHistoryViewBounds(LocalHistoricalPriceSeries series)
    {
        if (_fullHistoryViewEndIndex < 0 || _fullHistoryViewEndIndex >= series.Points.Count || _fullHistoryViewStartIndex < 0 || _fullHistoryViewStartIndex >= _fullHistoryViewEndIndex)
        {
            _fullHistoryViewStartIndex = 0;
            _fullHistoryViewEndIndex = series.Points.Count - 1;
        }

        return (_fullHistoryViewStartIndex, _fullHistoryViewEndIndex);
    }

    private void ShowHistoryCrosshair(double x, double y, double top, double height, LocalHistoricalPricePoint point)
    {
        if (_historyCrosshairLine is null || _historyCrosshairPoint is null || _historyHoverLabel is null)
        {
            var primaryBrush = (Brush)Application.Current.Resources["GuanlanPrimaryTextBrush"];
            _historyCrosshairLine = new Line
            {
                Stroke = primaryBrush,
                StrokeThickness = 1,
                Opacity = 0.9,
                IsHitTestVisible = false,
            };
            _historyCrosshairPoint = new Ellipse
            {
                Width = 8,
                Height = 8,
                Fill = (Brush)Application.Current.Resources["GuanlanPanelRaisedBrush"],
                Stroke = primaryBrush,
                StrokeThickness = 2,
                IsHitTestVisible = false,
            };
            _historyHoverLabel = new Border
            {
                Background = (Brush)Application.Current.Resources["GuanlanPanelRaisedBrush"],
                BorderBrush = primaryBrush,
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(3),
                Padding = new Thickness(9, 6, 9, 6),
                IsHitTestVisible = false,
                Child = new TextBlock
                {
                    FontSize = 13,
                    FontWeight = Microsoft.UI.Text.FontWeights.SemiBold,
                    Foreground = primaryBrush,
                },
            };
            HistoryPlotCanvas.Children.Add(_historyCrosshairLine);
            HistoryPlotCanvas.Children.Add(_historyCrosshairPoint);
            HistoryPlotCanvas.Children.Add(_historyHoverLabel);
        }

        _historyCrosshairLine.X1 = x;
        _historyCrosshairLine.X2 = x;
        _historyCrosshairLine.Y1 = top;
        _historyCrosshairLine.Y2 = top + height;
        _historyCrosshairLine.Visibility = Visibility.Visible;
        Canvas.SetLeft(_historyCrosshairPoint, x - _historyCrosshairPoint.Width / 2);
        Canvas.SetTop(_historyCrosshairPoint, y - _historyCrosshairPoint.Height / 2);
        _historyCrosshairPoint.Visibility = Visibility.Visible;
        ((TextBlock)_historyHoverLabel.Child).Text = $"{FormatDate(point.Date)}\n指数点位 {point.Close:N2}";
        Canvas.SetLeft(_historyHoverLabel, Math.Clamp(x + 14, 8, Math.Max(HistoryPlotCanvas.ActualWidth - 178, 8)));
        Canvas.SetTop(_historyHoverLabel, Math.Clamp(y - 56, top + 4, Math.Max(HistoryPlotCanvas.ActualHeight - 58, top + 4)));
        _historyHoverLabel.Visibility = Visibility.Visible;
    }

    private void ShowFullDetailHistoryCrosshair(double x, double y, double top, double height, LocalHistoricalPricePoint point)
    {
        if (_fullHistoryCrosshairLine is null || _fullHistoryCrosshairPoint is null || _fullHistoryHoverLabel is null)
        {
            var primaryBrush = (Brush)Application.Current.Resources["GuanlanPrimaryTextBrush"];
            _fullHistoryCrosshairLine = new Line
            {
                Stroke = primaryBrush,
                StrokeThickness = 1,
                Opacity = 0.9,
                IsHitTestVisible = false,
            };
            _fullHistoryCrosshairPoint = new Ellipse
            {
                Width = 8,
                Height = 8,
                Fill = (Brush)Application.Current.Resources["GuanlanPanelRaisedBrush"],
                Stroke = primaryBrush,
                StrokeThickness = 2,
                IsHitTestVisible = false,
            };
            _fullHistoryHoverLabel = new Border
            {
                Background = (Brush)Application.Current.Resources["GuanlanPanelRaisedBrush"],
                BorderBrush = primaryBrush,
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(3),
                Padding = new Thickness(9, 6, 9, 6),
                IsHitTestVisible = false,
                Child = new TextBlock
                {
                    FontSize = 13,
                    FontWeight = Microsoft.UI.Text.FontWeights.SemiBold,
                    Foreground = primaryBrush,
                },
            };
            FullDetailHistoryPlotCanvas.Children.Add(_fullHistoryCrosshairLine);
            FullDetailHistoryPlotCanvas.Children.Add(_fullHistoryCrosshairPoint);
            FullDetailHistoryPlotCanvas.Children.Add(_fullHistoryHoverLabel);
        }

        _fullHistoryCrosshairLine.X1 = x;
        _fullHistoryCrosshairLine.X2 = x;
        _fullHistoryCrosshairLine.Y1 = top;
        _fullHistoryCrosshairLine.Y2 = top + height;
        _fullHistoryCrosshairLine.Visibility = Visibility.Visible;
        Canvas.SetLeft(_fullHistoryCrosshairPoint, x - _fullHistoryCrosshairPoint.Width / 2);
        Canvas.SetTop(_fullHistoryCrosshairPoint, y - _fullHistoryCrosshairPoint.Height / 2);
        _fullHistoryCrosshairPoint.Visibility = Visibility.Visible;
        ((TextBlock)_fullHistoryHoverLabel.Child).Text = $"{FormatDate(point.Date)}\n指数点位 {point.Close:N2}";
        Canvas.SetLeft(_fullHistoryHoverLabel, Math.Clamp(x + 14, 8, Math.Max(FullDetailHistoryPlotCanvas.ActualWidth - 178, 8)));
        Canvas.SetTop(_fullHistoryHoverLabel, Math.Clamp(y - 56, top + 4, Math.Max(FullDetailHistoryPlotCanvas.ActualHeight - 58, top + 4)));
        _fullHistoryHoverLabel.Visibility = Visibility.Visible;
    }

    private void OpenIndexHistory_Click(object sender, RoutedEventArgs args)
    {
        FullDetailHistoryPlotCanvas.StartBringIntoView();
    }

    private sealed record HistoricalValuationFieldDefinition(string FieldName, string RoleText);

    private sealed record HistoricalValuationFieldRow(
        string FieldName,
        string RoleText,
        string CoverageText,
        string GateText)
    {
        public string AccessibleName => $"{FieldName}；{RoleText}；{CoverageText}；{GateText}";
    }

    private static IReadOnlyList<LocalHistoricalPricePoint> Downsample(IReadOnlyList<LocalHistoricalPricePoint> points, int maximumSamples)
    {
        if (points.Count <= maximumSamples)
        {
            return points;
        }

        var samples = new List<LocalHistoricalPricePoint>(maximumSamples);
        for (var index = 0; index < maximumSamples; index++)
        {
            var sourceIndex = (int)Math.Round(index * (points.Count - 1d) / (maximumSamples - 1d));
            samples.Add(points[sourceIndex]);
        }

        return samples;
    }

    private async void ShowValuationMethodDetails_Click(object sender, RoutedEventArgs e)
    {
        var content = new StackPanel { Spacing = 12 };
        content.Children.Add(CreateValuationMethodBlock("宽基指数", "PE、PB、盈利收益率；核验历史口径、来源日期与样本完整性。"));
        content.Children.Add(CreateValuationMethodBlock("红利 / 低波", "股息率 TTM、PE、分红持续性；核验收益、分红与价格口径。"));
        content.Children.Add(CreateValuationMethodBlock("消费 / 医药", "PE、ROE、PS、盈利稳定性；亏损或高研发企业不强制使用 PE。"));
        content.Children.Add(CreateValuationMethodBlock("科技 / 新能源 / 周期制造", "PEG、PS、盈利周期、PB、资本开支；低 PE 本身不等于低估。"));
        content.Children.Add(CreateValuationMethodBlock("金融", "PB、ROE、股息率 TTM；核验资本约束与指标口径。"));
        content.Children.Add(CreateValuationMethodBlock("海外 / 商品 / 固收现金", "使用独立模型：汇率、供需、实际利率、收益率、久期或信用利差；不套用股票估值指标。"));
        var dialog = new ContentDialog { Title = "指数估值方法", PrimaryButtonText = "关闭", DefaultButton = ContentDialogButton.Primary, XamlRoot = XamlRoot, Content = new ScrollViewer { MaxHeight = 520, Content = content } };
        await dialog.ShowAsync();
    }

    private static StackPanel CreateValuationMethodBlock(string title, string detail)
    {
        var block = new StackPanel { Spacing = 3 };
        block.Children.Add(new TextBlock { Text = title, FontWeight = Microsoft.UI.Text.FontWeights.SemiBold, Foreground = new SolidColorBrush(Windows.UI.Color.FromArgb(255, 241, 243, 245)) });
        block.Children.Add(new TextBlock { Text = detail, TextWrapping = TextWrapping.Wrap, Foreground = new SolidColorBrush(Windows.UI.Color.FromArgb(255, 136, 146, 160)) });
        return block;
    }

    private void ToggleResearchAssistant_Click(object sender, RoutedEventArgs args)
    {
        var shouldShow = LocalResearchAssistantPanel.Visibility != Visibility.Visible;
        SetResearchAssistantVisibility(shouldShow);
        if (shouldShow)
        {
            RefreshLocalResearchBriefButton_Click(sender, args);
        }
    }

    private void SetResearchAssistantVisibility(bool isVisible)
    {
        LocalResearchAssistantPanel.Visibility = isVisible ? Visibility.Visible : Visibility.Collapsed;
        ResearchAssistantColumn.Width = isVisible ? new GridLength(360) : new GridLength(0);
        ResearchAssistantToggleButton.Content = isVisible ? "收起助手" : "研究助手";
    }
    private void WorkspaceNavigation_SelectionChanged(NavigationView sender, NavigationViewSelectionChangedEventArgs args)
    {
        if (args.SelectedItemContainer?.Tag is not string section)
        {
            return;
        }

        WorkspaceTitle.Text = section;
        var boundary = ModuleBoundaryBySection.TryGetValue(section, out var configured)
            ? configured
            : (Title: "受限模块", Detail: "该模块当前未配置；不会展示未验证数据或研究结论。", Tag: "受限模式");
        WorkspaceDescription.Text = boundary.Detail;
        var isDataCenter = string.Equals(section, "数据中心", StringComparison.Ordinal);
        var isMarketOverview = string.Equals(section, "市场总览", StringComparison.Ordinal);
        var isValuationResearch = string.Equals(section, "估值研究", StringComparison.Ordinal);
        var isBacktest = string.Equals(section, "策略回测", StringComparison.Ordinal);
        var isReports = string.Equals(section, "研究报告", StringComparison.Ordinal);
        var isIndexResearch = string.Equals(section, "指数研究", StringComparison.Ordinal);
        if (!isIndexResearch)
        {
            _showingPermanentIdentityRestriction = false;
            UpdateCatalogRecoveryState(_startupLoad.IsLoading);
        }
        var usesResearchWorkspace = !isDataCenter && !isValuationResearch && !isBacktest && !isReports;

        // The valuation landing page is a decision surface, not a policy wall.
        // Its card already presents the formal-valuation state and on-demand method link.
        var usesFocusedResearchChrome = isValuationResearch || isIndexResearch;
        // The market landing panel owns its own hero heading. Keeping the shell
        // heading above it duplicates the same idea and makes the first screen
        // read like a tutorial instead of a focused research product.
        WorkspaceTitle.Visibility = Visibility.Visible;
        WorkspaceDescription.Visibility = Visibility.Collapsed;
        WorkspaceSectionCaption.Visibility = Visibility.Collapsed;
        ResearchModelStatus.Visibility = Visibility.Collapsed;
        RuntimeStatus.Visibility = isDataCenter ? Visibility.Visible : Visibility.Collapsed;

        if (usesResearchWorkspace)
        {
            // A verified monitoring envelope is more specific than the generic
            // workspace copy and must remain visible after navigation changes.
            ApplyMonitoringStatusResult(_monitoringStatusSnapshot);
        }
        else
        {
            RuntimeStatusTitle.Text = boundary.Title;
            RuntimeStatusDetail.Text = boundary.Detail;
            RuntimeStatusTag.Text = boundary.Tag;
        }

        ResearchWorkspacePanel.Visibility = usesResearchWorkspace ? Visibility.Visible : Visibility.Collapsed;
        MarketIntelligenceCenterPanel.Visibility = isIndexResearch ? Visibility.Collapsed : Visibility.Visible;
        CatalogWorkspacePanel.Visibility = isIndexResearch ? Visibility.Collapsed : Visibility.Visible;
        IndexResearchDetailPanel.Visibility = isIndexResearch ? Visibility.Visible : Visibility.Collapsed;
        DataCenterPanel.Visibility = isDataCenter ? Visibility.Visible : Visibility.Collapsed;
        ValuationResearchPanel.Visibility = isValuationResearch ? Visibility.Visible : Visibility.Collapsed;
        BacktestPanel.Visibility = isBacktest ? Visibility.Visible : Visibility.Collapsed;
        BacktestReadinessPanel.Visibility = isBacktest ? Visibility.Visible : Visibility.Collapsed;
        ReportsPanel.Visibility = isReports ? Visibility.Visible : Visibility.Collapsed;

        UIElement activeSurface = isIndexResearch
            ? IndexResearchDetailPanel
            : isDataCenter
                ? DataCenterPanel
                : isValuationResearch
                    ? ValuationResearchPanel
                    : isBacktest
                        ? BacktestPanel
                        : isReports
                            ? ReportsPanel
                            : MarketIntelligenceCenterPanel;
        PlayWorkspaceEntrance(activeSurface);
        // Each workspace owns its own reading position; never inherit the long
        // index-detail scroll offset when returning to the market catalogue.
        DispatcherQueue.TryEnqueue(() => ResearchContentScrollViewer.ChangeView(null, 0, null, true));

        SetResearchAssistantVisibility(false);

        // The research workspace is useful only once an identity is in focus.
        // Select the verified CSI 300 identity on first entry so the user sees
        // the per-index model and its gates rather than an empty detail surface.
        // This is presentation-only: ShowVerifiedEntry cannot start monitoring,
        // open SQLite, query a provider, or loosen any formal-valuation gate.
        if (isIndexResearch) RestoreCurrentResearchPage();
        if (isBacktest)
        {
            BacktestReadinessStatus.Text = BuildBacktestReadinessStatus(_verifiedCatalogEntries);
        }
    }

    /// <summary>
    /// Gives navigation a single, restrained continuity cue. The animation is
    /// skipped when Windows has disabled animations, and never changes data or
    /// status semantics.
    /// </summary>
    private static void PlayWorkspaceEntrance(UIElement surface)
    {
        if (surface.Visibility != Visibility.Visible || !new Windows.UI.ViewManagement.UISettings().AnimationsEnabled)
        {
            return;
        }

        var visual = ElementCompositionPreview.GetElementVisual(surface);
        var compositor = visual.Compositor;
        var easing = compositor.CreateCubicBezierEasingFunction(new Vector2(0f, 0f), new Vector2(0.2f, 1f));
        var opacity = compositor.CreateScalarKeyFrameAnimation();
        opacity.InsertKeyFrame(0f, 0f);
        opacity.InsertKeyFrame(1f, 1f, easing);
        opacity.Duration = TimeSpan.FromMilliseconds(280);

        var offset = compositor.CreateVector3KeyFrameAnimation();
        offset.InsertKeyFrame(0f, new Vector3(0f, 8f, 0f));
        offset.InsertKeyFrame(1f, Vector3.Zero, easing);
        offset.Duration = TimeSpan.FromMilliseconds(320);

        visual.StopAnimation("Opacity");
        visual.StopAnimation("Offset");
        visual.Opacity = 0f;
        visual.Offset = new Vector3(0f, 8f, 0f);
        visual.StartAnimation("Opacity", opacity);
        visual.StartAnimation("Offset", offset);
    }
}






