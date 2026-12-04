using System.Diagnostics;
using System.Globalization;
using System.Text;
using System.Text.Json;
using Microsoft.UI;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Input;
using Microsoft.UI.Xaml.Media;
using Microsoft.UI.Xaml.Shapes;
using Windows.Foundation;

namespace GuanlanDesktop.Controls;

/// <summary>
/// Full-resolution, per-index daily research surface. Querying is local and
/// read-only: the child process has no credential, provider or schedule action.
/// The chart never creates weekend rows, interpolated valuations or fake zeros.
/// </summary>
public sealed partial class DailyResearchChart : UserControl
{
    private static readonly SolidColorBrush Primary = new(Windows.UI.Color.FromArgb(255, 241, 243, 245));
    private static readonly SolidColorBrush Secondary = new(Windows.UI.Color.FromArgb(255, 154, 165, 181));
    private static readonly SolidColorBrush Accent = new(Windows.UI.Color.FromArgb(255, 85, 164, 255));
    private ChartThemePalette PlotPalette => ChartThemePalette.For(lightTheme);
    private Brush PlotBrush(Brush brush)
    {
        if (ReferenceEquals(brush, Primary)) return Hex(PlotPalette.Text);
        if (ReferenceEquals(brush, Secondary)) return Hex(PlotPalette.Muted);
        if (brush is SolidColorBrush solid)
        {
            var c = solid.Color;
            string hex = $"#{c.R:X2}{c.G:X2}{c.B:X2}";
            return Hex(ChartThemePalette.Series(hex, lightTheme));
        }
        return brush;
    }
    private readonly Canvas plot = new() { Height = 420, Background = new SolidColorBrush(Colors.Transparent) };
    private readonly TextBlock status = new() { Text = "选择指数后加载日频数据", Foreground = Secondary, TextWrapping = TextWrapping.Wrap };
    private readonly ChartQueryFeedback queryFeedback = new();
    private readonly TextBlock queryFeedbackText = new() { FontSize = 14, Foreground = Secondary,
        TextWrapping = TextWrapping.Wrap, Visibility = Visibility.Collapsed };
    private readonly TextBlock readout = new() { FontSize = 20, Foreground = Primary, TextWrapping = TextWrapping.Wrap };
    private readonly ComboBox metric = new() { MinWidth = 140, Height = 36, VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(0, 0, 8, 0) };
    private readonly ComboBox horizon = new() { MinWidth = 125 };
    private readonly ComboBox perspective = new() { MinWidth = 175 };
    private readonly StackPanel advancedSettings = new() { Spacing = 12 };
    private readonly DatePicker from = new() { Header = "开始日期", Language = "zh-CN", MonthFormat = "{month.integer}月", DayFormat = "{day.integer}日", YearFormat = "{year.full}年" };
    private readonly DatePicker to = new() { Header = "结束日期", Language = "zh-CN", MonthFormat = "{month.integer}月", DayFormat = "{day.integer}日", YearFormat = "{year.full}年" };
    private readonly Line vertical = new() { Stroke = Primary, StrokeThickness = 1, IsHitTestVisible = false };
    private readonly Line horizontal = new() { Stroke = Secondary, StrokeThickness = .5, IsHitTestVisible = false };
    private readonly TextBlock tooltipText = new() { Foreground = Primary, TextWrapping = TextWrapping.Wrap, FontSize = 13 };
    private readonly Border tooltip;
    private JsonElement[] rows = [];
    private HashSet<int> calendarBreaks = [];
    private ChartDateCache dateCache = new([]);
    private string code = "", name = "";
    private int left, right, requestVersion;
    private double min, max;
    private double? dragX;
    private ChartViewportGesture? mouseGesture;
    private ChartGestureContext mouseContext;
    private ChartViewportGesture? touchGesture;
    private ChartGestureContext touchContext;
    private CancellationTokenSource? queryCancellation;
    private Microsoft.UI.Dispatching.DispatcherQueueTimer? redrawTimer;
    private long renderRevision;
    private Microsoft.UI.Dispatching.DispatcherQueueTimer? localRefreshTimer;
    private bool queryInProgress;
    private readonly ChartSettingsRefreshGuard settingsRefreshGuard = new();
    private readonly ChartDateDraft dateDraft = new();
    private bool drawing;
    private bool ready;
    private long pointerMoveCount;
    private string? queryStart, queryEnd;
    public event Action<string, string>? HistoryCoverageUpdated;

    private void PublishHistoryCoverage(JsonElement response)
    {
        if (!response.TryGetProperty("historyCoverage", out var coverage)
            || Text(coverage, "indexCode") != Text(response, "indexCode")
            || Text(response, "requestedIndexCode") != code
            || Text(coverage, "scope") != "retained_price_history"
            || !coverage.TryGetProperty("pointCount", out var countElement)
            || !countElement.TryGetInt32(out var count) || count < 0) return;
        if (count == 0)
        {
            HistoryCoverageUpdated?.Invoke(code, "尚无本机历史点位记录");
            return;
        }
        if (!DateOnly.TryParseExact(Text(coverage, "startDate"), "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out var start)
            || !DateOnly.TryParseExact(Text(coverage, "endDate"), "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out var end)
            || start > end || end > DateOnly.FromDateTime(DateTime.Today)
            || count > end.DayNumber - start.DayNumber + 1) return;
        HistoryCoverageUpdated?.Invoke(code, $"{start:yyyy-MM-dd} — {end:yyyy-MM-dd} · {count:N0} 个已保留交易日点位");
    }

    public DailyResearchChart()
    {
        tooltip = new Border { Child = tooltipSurface, Width = 340, Padding = new Thickness(18),
            Background = Hex("#1C2430"), CornerRadius = new CornerRadius(6),
            BorderBrush = Hex("#415064"), BorderThickness = new Thickness(1), IsHitTestVisible = false,
            HorizontalAlignment = HorizontalAlignment.Left, VerticalAlignment = VerticalAlignment.Top,
            Visibility = Visibility.Collapsed };
        InitializeTooltipSurface();
        var root = new StackPanel { Spacing = 10 };
        root.Children.Add(latestMetricsPanel);
        root.Children.Add(queryFeedbackText); // Short failures stay outside the collapsed diagnostics.
        AutomationProperties.SetAutomationId(queryFeedbackText, "DailyResearchQueryFeedback");
        var toolbar = new CommandBar { DefaultLabelPosition = CommandBarDefaultLabelPosition.Right,
            HorizontalAlignment = HorizontalAlignment.Left, IsDynamicOverflowEnabled = true,
            Background = new SolidColorBrush(Colors.Transparent), Padding = new Thickness(0),
            Margin = new Thickness(0, 4, 0, 0) };
        AutomationProperties.SetAutomationId(toolbar, "HistoryChartToolbar");
        AutomationProperties.SetName(toolbar, "图表工具栏");
        AddItems(metric, [("指数点位", "closePrice"), ("PE（来源口径）", "peSource"), ("PE-TTM", "peTtm"), ("PE 静态", "peLyr"), ("PB", "pb"),
            ("PS-TTM", "psTtm"), ("股息率", "dividendYield"), ("综合估值", "compositePercentile")]);
        AddItems(horizon, [("百分位 · 1年", "1y"), ("百分位 · 3年", "3y"), ("百分位 · 5年", "5y"), ("百分位 · 10年", "10y"), ("百分位 · 全部", "all")]);
        horizon.SelectedIndex = 3;
        AddItems(perspective, [("当时估值百分位", "pit"), ("当前视角历史百分位", "current")]);
        toolbar.PrimaryCommands.Add(new AppBarElementContainer { Content = metric });
        var statistics = new StackPanel { Spacing = 12 };
        statistics.Children.Add(horizon); statistics.Children.Add(perspective);
        var refresh = new Button { Content = "刷新日频数据" };
        refresh.Click += (_, _) => LoadIndex(code);
        statistics.Children.Add(refresh);
        advancedSettings.Children.Add(statistics);
        // Native overflow keeps every operation reachable without a clipped
        // horizontal rail. Selectors retain their labels at compact widths.
        root.Children.Add(toolbar);
        var ranges = new ComboBox { MinWidth = 140, Height = 36, VerticalAlignment = VerticalAlignment.Center, PlaceholderText = "时间范围", Margin = new Thickness(0, 0, 8, 0) };
        AutomationProperties.SetAutomationId(ranges, "HistoryChartQuickRange");
        AutomationProperties.SetName(ranges, "时间范围");
        foreach (var preset in GuanlanDesktop.Services.ResearchDateRange.Presets)
        {
            ranges.Items.Add(new ComboBoxItem { Content = preset.Label, Tag = preset.Key });
        }
        ranges.SelectionChanged += (_, _) =>
        {
            if (ready && ranges.SelectedItem is ComboBoxItem { Tag: string range })
            {
                SetRange(range);
                // The viewport can subsequently be dragged or zoomed. Do not
                // leave a preset label claiming it still describes that range.
                ranges.SelectedIndex = -1;
            }
        };
        // Keep date range on the working surface ahead of secondary commands.
        toolbar.PrimaryCommands.Add(new AppBarElementContainer { Content = ranges, DynamicOverflowOrder = 4 });
        // A settings flyout is narrower than the desktop canvas. Keep the
        // complete date and apply action reachable without horizontal scrolling.
        var dates = new StackPanel { Spacing = 8, HorizontalAlignment = HorizontalAlignment.Stretch };
        AutomationProperties.SetAutomationId(from, "HistoryChartStartDate");
        AutomationProperties.SetAutomationId(to, "HistoryChartEndDate");
        from.HorizontalAlignment = to.HorizontalAlignment = HorizontalAlignment.Stretch;
        dates.Children.Add(from); dates.Children.Add(to);
        var apply = new Button { Content = "应用日期", HorizontalAlignment = HorizontalAlignment.Right };
        AutomationProperties.SetAutomationId(apply, "HistoryChartApplyDates");
        apply.Click += (_, _) => ApplyDates(); dates.Children.Add(apply);
        advancedSettings.Children.Add(dates);
        var advanced = new AppBarButton { Label = "设置", Icon = new SymbolIcon(Symbol.Setting), DynamicOverflowOrder = 3,
            Flyout = new Flyout { Content = new ScrollViewer { Content = advancedSettings, MaxHeight = 500, MaxWidth = 760 } } };
        advanced.Flyout.Opened += (_, _) => settingsRefreshGuard.Open();
        advanced.Flyout.Closed += (_, _) => settingsRefreshGuard.Close();
        AutomationProperties.SetAutomationId(advanced, "HistoryChartAdvancedSettings");
        toolbar.SecondaryCommands.Add(advanced);
        root.Children.Add(status); root.Children.Add(readout); root.Children.Add(plotHost);
        root.Children.Add(new TextBlock { Text = "逐日数据 · 悬停预览 · 单击图表停留阅读 · 滚轮缩放 · 逐日按钮 F6 打开悬浮详情", FontSize = 13, Foreground = Secondary });
        root.Children.Add(latestPerformancePanel);
        Content = root;
        InitializeProfessionalChart(root, toolbar);
        InitializeDailyNavigation(root);
        AutomationProperties.SetAutomationId(this, "DailyResearchChart");
        AutomationProperties.SetAutomationId(plot, "DailyResearchPlot");
        AutomationProperties.SetName(plot, "每日交易日图表，悬停显示日期与原始值，滚轮缩放，左右拖动");
        AutomationProperties.SetAutomationId(readout, "DailyResearchReadout");
        ToolTipService.SetToolTip(readout, "每个点对应一个交易日；横轴随缩放显示年、月或日刻度，不改变数据频率。");
        AutomationProperties.SetAutomationId(status, "DailyResearchQueryStatus");
        AutomationProperties.SetAutomationId(perspective, "HistoryChartPerspective");
        metric.SelectionChanged += (_, _) => { if (ready) LoadIndex(code); };
        horizon.SelectionChanged += (_, _) => { if (ready) LoadIndex(code); };
        perspective.SelectionChanged += (_, _) => { if (ready) LoadIndex(code); };
        plot.SizeChanged += (_, _) => Draw();
        // The interactive tooltip is a sibling of plot, not its child. Its
        // scroll/tap/drag events cannot bubble into these chart handlers.
        plot.AddHandler(UIElement.PointerMovedEvent, new PointerEventHandler(Hover), true);
        plot.PointerExited += (_, _) => { if (!tooltipLocked && dragX is null) HidePointer(); };
        plot.PointerWheelChanged += Zoom;
        plot.PointerPressed += (_, e) =>
        {
            // Touch is owned by Manipulation events. Capturing it here would
            // apply both mouse-style drag and touch translation to one gesture.
            if (e.Pointer.PointerDeviceType != Microsoft.UI.Input.PointerDeviceType.Mouse) return;
            if (!e.GetCurrentPoint(plot).Properties.IsLeftButtonPressed || rows.Length < 2 || right < left) return;
            if (tooltipLocked) HidePointer();
            dragX = e.GetCurrentPoint(plot).Position.X;
            mouseGesture = CreateViewportGesture(dragX.Value);
            mouseContext = new(requestVersion, naturalAxis, PlotWidth);
            plot.CapturePointer(e.Pointer); e.Handled = true;
        };
        plot.PointerReleased += (_, e) => { dragX = null; mouseGesture = null; plot.ReleasePointerCapture(e.Pointer); };
        plot.PointerCaptureLost += (_, _) => { dragX = null; mouseGesture = null; };
        Loaded += (_, _) =>
        {
            if (localRefreshTimer is null)
            {
                localRefreshTimer = DispatcherQueue.CreateTimer();
                localRefreshTimer.Interval = TimeSpan.FromMinutes(1);
                localRefreshTimer.IsRepeating = true;
                localRefreshTimer.Tick += (_, _) =>
                {
                    if (IsLoaded && ready && !queryInProgress && !settingsRefreshGuard.IsOpen && dragX is null && touchGesture is null
                        && !string.IsNullOrWhiteSpace(code)) LoadIndex(code, backgroundRefresh: true);
                };
            }
            localRefreshTimer.Start();
        };
        Unloaded += (_, _) => { HidePointer(); touchGesture = null; CancelMouseDrag(); redrawTimer?.Stop(); localRefreshTimer?.Stop(); queryCancellation?.Cancel(); SaveSettings(); FlushSettings(); };
        ready = true;
    }

    private static void AddItems(ComboBox box, (string label, string tag)[] items)
    {
        foreach (var item in items) box.Items.Add(new ComboBoxItem { Content = item.label, Tag = item.tag });
        box.SelectedIndex = 0;
    }
    private static string SelectedTag(ComboBox box) => (string)((ComboBoxItem)box.SelectedItem).Tag;
    private static double? Number(JsonElement row, string key) => row.TryGetProperty(key, out var value)
        && value.ValueKind == JsonValueKind.Number && value.TryGetDouble(out var d) && double.IsFinite(d) ? d : null;
    private static string Text(JsonElement row, string key) => row.TryGetProperty(key, out var v) && v.ValueKind == JsonValueKind.String ? v.GetString() ?? "—" : "—";
    private static string Format(JsonElement row, string key, string unit = "") => Number(row, key) is { } value ? $"{value:N2}{unit}" : "—";

    private void RenderQueryFeedback()
    {
        queryFeedbackText.Text = queryFeedback.Text;
        queryFeedbackText.Visibility = queryFeedbackText.Text.Length == 0 ? Visibility.Collapsed : Visibility.Visible;
        AutomationProperties.SetName(queryFeedbackText, queryFeedbackText.Text);
    }

    private void ClearPublishedQuery()
    {
        rows = []; calendarBreaks = []; dateCache = new([]); chartResponse = default;
        left = 0; right = -1; name = "";
        ResetMetricCapabilities();
        HidePointer();
        tooltipText.Text = lastTooltipContent = measuredTooltipContent = "";
        tooltipBody.Children.Clear();
        AutomationProperties.SetName(tooltip, "");
        ToolTipService.SetToolTip(snapshotGrid, null);
        ToolTipService.SetToolTip(summary, null);
        ToolTipService.SetToolTip(readout, null);
        AutomationProperties.SetName(statisticsBody, "");
        AutomationProperties.SetHelpText(plot, "");
        plot.Children.Clear(); regimeStrip.Children.Clear();
        rangeNavigator.SetRange(0, 0, 0, "—", "—");
        ClearSnapshot();
        ClearPinnedPoint(); metricCoverageBody.Children.Clear();
        latestMetricsPanel.Children.Clear(); latestMetricsDetails.Children.Clear();
        latestPerformancePanel.Children.Clear(); statisticsBody.Children.Clear();
        methodValues.Children.Clear();
        methodVerdict.Text = methodDetails.Text = methodDate.Text = "";
        bandCoverage.Content = ""; bandCoverage.IsEnabled = false; bandCoverage.Visibility = Visibility.Collapsed;
        locatedSegment = -1;
        summary.Text = regimeSummary.Text = readout.Text = latestObservationText.Text = latestObservationDetails.Text = "";
        latestValuationReadout.Text = regimeStatisticsText.Text = methodHeading.Text = "";
        latestObservationExpander.IsExpanded = regimeStatisticsExpander.IsExpanded = false;
        rebuildingRegimeFilter = false;
        int savedRegimeFilter = regimeFilter;
        try { RefreshRegimeFilter(); }
        finally { regimeFilter = savedRegimeFilter; }
        AutomationProperties.SetHelpText(this, "");
        AutomationProperties.SetHelpText(readout, "");
        // Date editors and saved query choices are user input, not published
        // data; clearing a failed presentation must not discard that draft.
    }

    public async void LoadIndex(string canonicalId, string? startDate = null, string? endDate = null, bool explicitRange = false,
        bool backgroundRefresh = false, bool resetViewport = false)
    {
        if (string.IsNullOrWhiteSpace(canonicalId) || !ready) return;
        // A new identity must load immediately; same-index monitoring refreshes
        // must never interrupt an explicit date/metric query or an active edit.
        backgroundRefresh = backgroundRefresh && code == canonicalId;
        if (backgroundRefresh && !settingsRefreshGuard.CanStartBackgroundRefresh(
            IsLoaded, queryInProgress, dragX is not null || touchGesture is not null)) return;
        if (code != canonicalId)
        {
            // Opening an index starts with its price history. Same-index
            // refreshes retain the user's deliberately selected analysis mode.
            ready = false;
            try { metric.SelectedIndex = 0; chartMode.SelectedIndex = 0; }
            finally { ready = true; }
            hiddenSeries.Remove("closePrice");
            regimeFilter = 0;
        }
        // Viewport and percentile horizon are independent in both perspectives.
        // Current view uses one fixed 1/3/5/10y/all reference distribution;
        // PIT uses a rolling distribution ending on each historical date.
        horizon.IsEnabled = true;
        // Point levels have no valuation percentile. Normalize old saved
        // combinations too, before capturing the request and saving settings.
        if (SourceMetric == "close" && SelectedTag(chartMode) is not ("raw" or "price_state"))
        {
            ready = false;
            try { chartMode.SelectedIndex = 0; } // Original daily price series.
            finally { ready = true; }
        }
        bool sameIndex = code == canonicalId;
        string? previousStart = sameIndex ? queryStart : null;
        string? previousEnd = sameIndex ? queryEnd : null;
        SaveSettings(); // Capture the previous index before changing its identity.
        if (resetViewport) viewSettings.ResetToFullHistory(canonicalId);
        else if (explicitRange) viewSettings.Ranges.Remove(canonicalId);
        code = canonicalId;
        ChartDateRange? viewport = !explicitRange && !resetViewport
            && viewSettings.Ranges.TryGetValue(code, out var savedView) ? savedView : null;
        bool restoredQuery = !sameIndex && viewSettings.QueryRanges.TryGetValue(code, out _);
        if (restoredQuery)
        { var saved = viewSettings.QueryRanges[code]; previousStart = saved.Start; previousEnd = saved.End; }
        else if (!sameIndex && viewport is not null)
        { previousStart = viewport.Start; previousEnd = viewport.End; } // Migrate old preferences once.
        if (explicitRange) { queryStart = startDate; queryEnd = endDate; }
        else
        {
            queryStart = previousStart ?? (!sameIndex && !restoredQuery ? DateTime.Today.AddYears(-1).ToString("yyyy-MM-dd") : null);
            queryEnd = previousEnd;
        }
        string? requestedStart = queryStart, requestedEnd = queryEnd;
        string requestedMetric = SourceMetric, requestedMode = SelectedTag(chartMode);
        string requestedPeriod = SelectedTag(horizon), requestedPerspective = SelectedTag(perspective);
        var version = ++requestVersion;
        queryFeedback.Begin(version, backgroundRefresh);
        RenderQueryFeedback();
        var settingsRevision = settingsRefreshGuard.Revision;
        queryInProgress = true;
        CancelMouseDrag();
        queryCancellation?.Cancel();
        using var requestCancellation = new CancellationTokenSource(TimeSpan.FromSeconds(30));
        queryCancellation = requestCancellation;
        var cancellation = requestCancellation.Token;
        bool presentationStarted = false;
        if (!backgroundRefresh)
        {
        ClearPublishedQuery();
        status.Text = "正在按所选日期重新计算…";
        }
        SaveSettings(); // Keep metric/mode changes even when loading fails or is cancelled.
        try
        {
            var start = new ProcessStartInfo
            {
                FileName = @"E:\观澜指数估值软件\guanlan\runtime\python\python.exe",
                UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true,
                RedirectStandardError = true, StandardOutputEncoding = Encoding.UTF8,
                WorkingDirectory = @"E:\观澜指数估值软件\guanlan"
            };
            foreach (var argument in new[] { "-I", "-B", @"E:\观澜指数估值软件\guanlan\daily_valuation\cli.py", "chart", "--code", code,
                "--period", requestedPeriod, "--perspective", requestedPerspective, "--metric", requestedMetric,
                "--chart-mode", requestedMode,
                "--include-bands", requestedMode == "valuation_band" ? "true" : "false",
                "--include-segments", requestedMode == "raw" ? "false" : "true",
                "--compact", "true" }) start.ArgumentList.Add(argument);
            if (requestedStart is not null) { start.ArgumentList.Add("--start-date"); start.ArgumentList.Add(requestedStart); }
            if (requestedEnd is not null) { start.ArgumentList.Add("--end-date"); start.ArgumentList.Add(requestedEnd); }
            using var process = Process.Start(start) ?? throw new IOException("daily_reader_not_started");
            void StopReader()
            {
                try { if (!process.HasExited) process.Kill(true); }
                catch (Exception ex) when (ex is InvalidOperationException or System.ComponentModel.Win32Exception) { }
            }
            using var registration = cancellation.Register(StopReader);
            var output = GuanlanDesktop.Services.ChartOutputReader.ReadAsync(process.StandardOutput,
                32 * 1024 * 1024, StopReader, cancellation);
            var errors = GuanlanDesktop.Services.ChartOutputReader.DrainAsync(process.StandardError, cancellation);
            // Observe all tasks, including cancelled reads; no abandoned pipe task.
            await Task.WhenAll(process.WaitForExitAsync(cancellation), output, errors);
            var json = await output;
            if (version != requestVersion) return;
            if (process.ExitCode != 0 || json.Length > 32 * 1024 * 1024) throw new IOException("daily_reader_failed");
            // Parse and validate every daily row off the UI thread. This closure uses
            // only request-local inputs; no WinUI controls or mutable chart state.
            var prepared = await Task.Run(() =>
            {
                cancellation.ThrowIfCancellationRequested();
                using var document = JsonDocument.Parse(json);
                var root = document.RootElement;
                var dailyRows = GuanlanDesktop.Services.ResearchChartResponse.Read(root, canonicalId,
                    requestedMetric, requestedMode, requestedPeriod, requestedPerspective,
                    requestedStart, requestedEnd, cancellation);
                GuanlanDesktop.Services.ChartPresentationContract.Validate(root);
                var dates = new ChartDateCache(dailyRows);
                var breaks = ChartCalendarBreaks.Build(root, dailyRows);
                cancellation.ThrowIfCancellationRequested();
                var capabilities = GuanlanDesktop.Services.ResearchMetricCapabilities.Build(
                    new(canonicalId, requestedStart, requestedEnd, requestedMetric, requestedMode,
                        requestedPeriod, requestedPerspective, requestedMode == "valuation_band"), dailyRows);
                return (Response: root.Clone(), Rows: dailyRows, Dates: dates, Breaks: breaks, Capabilities: capabilities);
            }, cancellation);
            // A newer selection may have arrived while the background work ran.
            // Publish the detached response and its matching date cache together.
            cancellation.ThrowIfCancellationRequested();
            if (!CanPublishPreparedResponse(version, backgroundRefresh, settingsRevision)) return;
            // A request failure can retain the old batch only while none of its
            // visible presentation has been replaced. Late display errors clear
            // the whole published batch instead of claiming an untrue rollback.
            presentationStarted = true;
            if (backgroundRefresh)
            {
                // Do not jump the viewport if the user started a gesture while
                // the read-only request ran. The next timer tick can retry.
                SaveSettings();
                viewport = viewSettings.Ranges.TryGetValue(code, out var currentView) ? currentView : null;
                HidePointer();
                ClearPinnedPoint();
                lastTooltipContent = "";
                locatedSegment = -1;
            }
            var response = prepared.Response;
            var loaded = prepared.Rows;
            var loadedDates = prepared.Dates;
            chartResponse = response;
            name = Text(response, "indexName");
            rows = loaded;
            calendarBreaks = prepared.Breaks;
            dateCache = loadedDates;
            metricCapabilities = prepared.Capabilities;
            ApplyMetricCapabilities();
            PublishHistoryCoverage(response);
            RefreshRegimeFilter();
            UpdateLatestObservation(response);
            UpdateMethodSummary(response);
            regimeStatisticsText.Text = ChartRegimeStatistics.Describe(response);
            UpdateStatisticsPanel(response);
            UpdateMetricCoverage(response);
            var coverage = response.GetProperty("dataCompleteness");
            status.Text = $"查询区间 {Text(response, "startDate")} — {Text(response, "endDate")} · {rows.Length:N0} 条日频记录\n" +
                (requestedPerspective == "current"
                    ? $"当前视角：固定统计样本 {Text(response, "referenceStartDate")} — {Text(response, "endDate")}；图表窗口不改变分位样本。"
                    : "当时估值：使用各日及之前的滚动历史样本。") +
                " " + (coverage.TryGetProperty("observationNotice", out var observationNotice)
                    && observationNotice.ValueKind == JsonValueKind.String
                    ? observationNotice.GetString() : Text(coverage, "calendarStatus"));
            if (rows.Length > 0)
            {
                // Read the current editors at publication time, not request
                // start: a user may have edited and dismissed the settings.
                var preserveDateDraft = dateDraft.Preserve(backgroundRefresh, from.Date, to.Date);
                left = 0; right = rows.Length - 1;
                if (viewport is not null)
                {
                    var (a, b) = viewport.Resolve(rows.Select(r => Text(r, "tradeDate")).ToArray(), requestedEnd);
                    if (a >= 0 && b >= a)
                    {
                        left = a; right = b;
                    }
                }
                if (!preserveDateDraft)
                {
                    from.Date = DateTimeOffset.Parse(Text(rows[left], "tradeDate"));
                    to.Date = DateTimeOffset.Parse(Text(rows[right], "tradeDate"));
                    dateDraft.Accept(from.Date, to.Date);
                }
                Draw();
                if (resetViewport) SaveSettings();
            }
            else Draw();
            queryFeedback.Complete(version, true, backgroundRefresh, rows.Length > 0);
            RenderQueryFeedback();
            var readTime = $"本机日频数据最近读取：{DateTime.Now:yyyy-MM-dd HH:mm:ss}";
            AutomationProperties.SetHelpText(this, readTime);
            AutomationProperties.SetHelpText(readout, readTime);
        }
        catch (Exception ex) when (ex is IOException or JsonException or InvalidOperationException or OperationCanceledException
            or System.ComponentModel.Win32Exception or ArgumentException or FormatException or OverflowException or KeyNotFoundException)
        {
            if (version == requestVersion)
            {
                if (presentationStarted) ClearPublishedQuery();
                status.Text = presentationStarted
                    ? "新数据未完成显示，已清空图表及相关详情；请稍后刷新。"
                    : backgroundRefresh && rows.Length > 0
                    ? "自动刷新暂不可用，保留上次数据及原日期。"
                    : "日频读取不可用；未显示旧数据或估值结论。";
                queryFeedback.Complete(version, false, backgroundRefresh, rows.Length > 0);
                RenderQueryFeedback();
            }
        }
        finally
        {
            if (ReferenceEquals(queryCancellation, requestCancellation)) queryCancellation = null;
            if (version == requestVersion) queryInProgress = false;
        }
    }

    private void SetRange(int years)
    {
        SetRange(years == 0 ? "all" : $"{years}y");
    }
    private void RestoreFullHistory()
    {
        if (string.IsNullOrWhiteSpace(code)) return;
        LoadIndex(code, null, null, explicitRange: true, resetViewport: true);
    }
    private void SetRange(string range)
    {
        // Change only the query boundaries; retain every returned trading day.
        var start = GuanlanDesktop.Services.ResearchDateRange.Start(range, DateOnly.FromDateTime(DateTime.Today));
        LoadIndex(code, start?.ToString("yyyy-MM-dd", System.Globalization.CultureInfo.InvariantCulture), null, true);
    }
    private void ApplyDates()
    {
        if (from.Date > to.Date)
        {
            status.Text = "开始日期不能晚于结束日期";
            queryFeedback.InvalidDates(); RenderQueryFeedback();
            return;
        }
        LoadIndex(code, from.Date.ToString("yyyy-MM-dd"), to.Date.ToString("yyyy-MM-dd"), true);
    }
    private void ZoomToDates()
    {
        if (rows.Length == 0 || from.Date > to.Date)
        {
            status.Text = "开始日期不能晚于结束日期";
            if (from.Date > to.Date) { queryFeedback.InvalidDates(); RenderQueryFeedback(); }
            return;
        }
        dateDraft.Accept(from.Date, to.Date); // Explicit segment navigation.
        queryFeedback.AcceptDates(); RenderQueryFeedback();
        left = Array.FindIndex(rows, r => string.CompareOrdinal(Text(r, "tradeDate"), from.Date.ToString("yyyy-MM-dd")) >= 0);
        right = Array.FindLastIndex(rows, r => string.CompareOrdinal(Text(r, "tradeDate"), to.Date.ToString("yyyy-MM-dd")) <= 0);
        if (left < 0 || right < left) { left = 0; right = -1; }
        Draw();
    }
    private double PlotWidth => Math.Max(1, plot.ActualWidth - (SelectedTag(chartMode) == "comparison" ? 150 : 90));
    private double X(int i) => 65 + (i - left) * PlotWidth / Math.Max(1, right - left);
    private double Y(double value) => 20 + (max - value) * 350 / Math.Max(.000001, max - min);

    private void Draw()
    {
        if (drawing) return;
        redrawTimer?.Stop();
        drawing = true;
        var clock = Stopwatch.StartNew();
        try
        {
            // The sibling overlay is not removed by plot.Children.Clear().
            // Invalidate it even when DrawProfessional takes an early return.
            HidePointer();
            SaveSettings();
            renderRevision++;
            UpdateDailyNavigation();
            DrawProfessional();
        }
        finally
        {
            drawing = false;
            AutomationProperties.SetHelpText(plot, $"绘制耗时 {clock.Elapsed.TotalMilliseconds:F1} ms；原始日频 {rows.Length} 条");
        }
    }

    /// <summary>Coalesce high-frequency wheel/drag/slider input to one frame.</summary>
    private void RequestDraw()
    {
        if (redrawTimer is null)
        {
            redrawTimer = DispatcherQueue.CreateTimer();
            redrawTimer.Interval = TimeSpan.FromMilliseconds(33);
            redrawTimer.IsRepeating = false;
            redrawTimer.Tick += (_, _) => Draw();
        }
        if (!redrawTimer.IsRunning) redrawTimer.Start();
    }

    private void DrawLegacy()
    {
        HidePointer();
        plot.Children.Clear();
        if (rows.Length == 0 || right < left || plot.ActualWidth < 120) return;
        var key = SelectedTag(metric);
        var values = rows.Skip(left).Take(right-left+1).Select(r => Number(r,key)).Where(v => v.HasValue).Select(v => v!.Value).ToArray();
        readout.Text = $"{Text(rows[left], "tradeDate")} — {Text(rows[right], "tradeDate")} · {right-left+1:N0} 个原始日频点";
        if (values.Length == 0)
        {
            Label("所选指标在此区间没有已验证的每日数据", 20, 160, Primary, 18);
            HidePointer(); plot.Children.Add(vertical); plot.Children.Add(horizontal);
            return;
        }
        var percentile = key.EndsWith("Percentile", StringComparison.Ordinal);
        min = percentile ? 0 : values.Min(); max = percentile ? 100 : values.Max();
        if (min == max) { min -= Math.Max(Math.Abs(min)*.01, .01); max += Math.Max(Math.Abs(max)*.01, .01); }
        for (int t=0;t<=4;t++)
        {
            double value=min+(max-min)*t/4;
            var grid = new Line { X1=65, X2=65+PlotWidth, Y1=Y(value), Y2=Y(value), Stroke=Secondary, Opacity=.18 };
            plot.Children.Add(grid); Label(value.ToString("N2"), 0, Y(value)-8, Secondary, 11);
        }
        Polyline? line = null;
        for (int i=left;i<=right;i++)
        {
            if (calendarBreaks.Contains(i)) line = null;
            if (Number(rows[i],key) is not { } value) { line=null; continue; }
            if (line is null) { line=new Polyline { Stroke=Accent, StrokeThickness=1.5, IsHitTestVisible=false }; plot.Children.Add(line); }
            line.Points.Add(new Point(X(i),Y(value))); // All daily values retained; no permanent sampling.
        }
        string lastYear=""; double lastLabel=-100;
        for (int i=left;i<=right;i++)
        {
            var day=Text(rows[i],"tradeDate"); var year=day[..4];
            if ((year!=lastYear || i==right) && X(i)-lastLabel>=32)
            { Label(right-left<90 ? day[5..] : year, X(i)-12, 384, Secondary, 11); lastLabel=X(i); }
            lastYear=year;
        }
        HidePointer(); plot.Children.Add(vertical); plot.Children.Add(horizontal);
    }
    private void Label(string text,double x,double y,Brush brush,double size)
    { var label=new TextBlock {Text=text,Foreground=PlotBrush(brush),FontSize=size,IsHitTestVisible=false}; Canvas.SetLeft(label,x); Canvas.SetTop(label,y); plot.Children.Add(label); }
    private void HidePointer()
    {
        ResetTooltipInteraction();
        vertical.Visibility=horizontal.Visibility=tooltip.Visibility=Visibility.Collapsed;
        AutomationProperties.SetItemStatus(plot, $"准星隐藏；指针事件 {pointerMoveCount}");
    }
    private ChartViewportGesture CreateViewportGesture(double pointerX)
    {
        var axis = Enumerable.Range(0, rows.Length).Select(i => naturalAxis
            ? (double)dateCache[i].DayNumber : i).ToArray();
        return new ChartViewportGesture(axis, left, right, PlotWidth, (pointerX - 65) / PlotWidth);
    }
    private void CancelMouseDrag()
    {
        bool captured = dragX is not null;
        dragX = null; mouseGesture = null;
        if (captured) plot.ReleasePointerCaptures();
    }
    private void Hover(object sender, PointerRoutedEventArgs e)
    {
        // Expose interaction state to native acceptance tooling without adding
        // diagnostic text to the investor's reading surface.
        pointerMoveCount++;
        AutomationProperties.SetItemStatus(plot, $"收到指针移动 {pointerMoveCount}");
        if (tooltipLocked) return;
        if (touchGesture is not null) return;
        if(rows.Length==0 || right<left) return;
        var position=e.GetCurrentPoint(plot).Position;
        if(dragX is { } origin && mouseGesture is not null)
        {
            // Resolve from the initial viewport, avoiding rounding drift on
            // slow pointer moves. Abort if the coordinate system has changed.
            if (!mouseContext.Matches(requestVersion, naturalAxis, PlotWidth))
                CancelMouseDrag();
            else
            {
                var next = mouseGesture.Resolve(1, position.X - origin);
                if (next.Left != left || next.Right != right)
                { left = next.Left; right = next.Right; RequestDraw(); }
            }
        }
        int i=NearestIndex(position.X);
        var row=rows[i];
        vertical.X1=vertical.X2=ChartX(i); vertical.Y1=20; vertical.Y2=370;
        horizontal.X1=65; horizontal.X2=65+PlotWidth; horizontal.Y1=horizontal.Y2=Math.Clamp(position.Y,20,370);
        UpdateStructuredTooltip(row);
        if (!PositionTooltip(ChartX(i))) return;
        vertical.Visibility=horizontal.Visibility=Visibility.Visible;
        AutomationProperties.SetItemStatus(plot, $"准星显示：{Text(row, "tradeDate")}");
        // Do not replace the wrapping viewport summary on every pointer move:
        // changing its line count moves the plot under the pointer, triggers
        // SizeChanged/Draw, and immediately hides the crosshair again.
        AutomationProperties.SetName(tooltip, tooltipText.Text);
    }
    private void Zoom(object sender, PointerRoutedEventArgs e)
    {
        if(rows.Length<2 || right<left) return;
        var current=e.GetCurrentPoint(plot); int old=right-left+1;
        if (current.Properties.MouseWheelDelta == 0 || dragX is not null || touchGesture is not null) return;
        if (tooltipLocked) HidePointer();
        int count=Math.Clamp((int)Math.Round(old*(current.Properties.MouseWheelDelta>0 ? .72 : 1/.72)),Math.Min(5,rows.Length),rows.Length);
        double ratio=Math.Clamp((current.Position.X-65)/PlotWidth,0,1); double anchor=left+ratio*(old-1);
        int previousLeft = left, previousRight = right;
        if (naturalAxis)
        {
            // Calendar spacing must use dates, not uniform trading-row indices.
            var gesture = CreateViewportGesture(current.Position.X);
            var next = gesture.Resolve(current.Properties.MouseWheelDelta > 0 ? 1 / .72 : .72, 0, 5);
            left = next.Left; right = next.Right;
        }
        else
        {
            left=Math.Clamp((int)Math.Round(anchor-ratio*(count-1)),0,rows.Length-count); right=left+count-1;
        }
        if (left != previousLeft || right != previousRight) RequestDraw();
        Hover(sender,e); e.Handled=true;
    }
}
