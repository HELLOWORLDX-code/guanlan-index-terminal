using System.Globalization;
using System.Runtime.InteropServices.WindowsRuntime;
using System.Text;
using System.Text.Json;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Input;
using Microsoft.UI.Xaml.Media;
using Microsoft.UI.Xaml.Media.Imaging;
using Microsoft.UI.Xaml.Shapes;
using Windows.Foundation;
using Windows.Graphics.Imaging;

namespace GuanlanDesktop.Controls;

/// <summary>Native daily chart geometry. Every pointer reads the original daily row.</summary>
public sealed partial class DailyResearchChart
{
    private readonly ComboBox chartMode = new() { MinWidth = 140, Height = 36, VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(0, 0, 8, 0) };
    private readonly ComboBox regimeFilterBox = new() { MinWidth = 150, PlaceholderText = "估值阶段筛选" };
    private int regimeFilter;
    private bool rebuildingRegimeFilter;
    private readonly ChartRangeNavigator rangeNavigator = new();
    private readonly TextBlock summary = new() { FontSize = 17, TextWrapping = TextWrapping.Wrap };
    private readonly Button bandCoverage = new() { HorizontalAlignment = HorizontalAlignment.Left, Visibility = Visibility.Collapsed };
    private readonly TextBlock latestObservationText = new() { FontSize = 19, TextWrapping = TextWrapping.Wrap };
    private readonly TextBlock latestObservationDetails = new() { FontSize = 14, TextWrapping = TextWrapping.Wrap };
    private readonly Expander latestObservationExpander = new() { Header = "数据状态", HorizontalAlignment = HorizontalAlignment.Stretch };
    private readonly TextBlock regimeSummary = new() { TextWrapping = TextWrapping.Wrap };
    private readonly TextBlock regimeStatisticsText = new() { FontSize = 15, TextWrapping = TextWrapping.Wrap };
    private readonly Expander regimeStatisticsExpander = new() { Header = "历史阶段统计", HorizontalAlignment = HorizontalAlignment.Stretch };
    private readonly Canvas regimeStrip = new() { Height = 16, Background = new SolidColorBrush(Microsoft.UI.Colors.Transparent) };
    private readonly HashSet<string> hiddenSeries = [];
    private GuanlanDesktop.Models.AutomaticAssessmentPlan? assessmentPlan;
    private readonly TextBlock methodHeading = new() { FontSize = 20, TextWrapping = TextWrapping.Wrap };
    private readonly TextBlock methodVerdict = new() { FontSize = 16, TextWrapping = TextWrapping.Wrap };
    private readonly TextBlock methodDetails = new() { FontSize = 14, TextWrapping = TextWrapping.Wrap };
    private readonly TextBlock methodDate = new() { FontSize = 14, TextWrapping = TextWrapping.Wrap };
    private readonly StackPanel methodValues = new() { Spacing = 16 };

    public void SetAssessmentPlan(GuanlanDesktop.Models.AutomaticAssessmentPlan? plan)
    {
        assessmentPlan = plan;
        methodHeading.Text = "正在匹配估值方法…";
        methodVerdict.Text = methodDetails.Text = "";
        methodDate.Text = "";
        methodValues.Children.Clear();
    }

    private void UpdateMethodSummary(JsonElement response)
    {
        var result = GuanlanDesktop.Services.ResearchMethodSummary.Build(assessmentPlan, response, DateOnly.FromDateTime(DateTime.Today));
        methodHeading.Text = result.Method;
        methodVerdict.Text = result.Verdict;
        methodDetails.Text = result.Details;
        methodDate.Text = result.DateLabel;
        latestValuationReadout.Text = result.Observations.Count > 0
            ? result.Method + " · " + string.Join(" / ", result.Observations.Select(o => o.State))
                + " · " + result.DateLabel.Split('\n').Last()
            : result.Verdict;
        methodVerdict.Visibility = result.Observations.Count == 0 ? Visibility.Visible : Visibility.Collapsed;
        methodValues.Children.Clear();
        foreach (var observation in result.Observations)
        {
            var section = new StackPanel { Spacing = 8 };
            var row = new Grid { ColumnSpacing = 16 };
            row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            row.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            row.Children.Add(new TextBlock { Text = observation.Label, FontSize = 16, VerticalAlignment = VerticalAlignment.Center });
            var value = new TextBlock { Text = observation.Value, FontSize = 28 };
            Grid.SetColumn(value, 1);
            row.Children.Add(value);
            section.Children.Add(row);
            section.Children.Add(new ProgressBar { Minimum = 0, Maximum = 100, Value = observation.Percentile,
                Height = 4, HorizontalAlignment = HorizontalAlignment.Stretch });
            section.Children.Add(new TextBlock { Text = $"历史分位 {observation.Percentile:N2}%  ·  {observation.State}",
                FontSize = 16, TextWrapping = TextWrapping.Wrap });
            section.Children.Add(new TextBlock { Text = $"估值带 {observation.Band}  ·  {observation.DistanceToNext}",
                FontSize = 14, Foreground = Secondary, TextWrapping = TextWrapping.Wrap });
            methodValues.Children.Add(section);
        }
    }
    private static readonly (string Key, string Field, string Label, string Color)[] OverlayMetrics =
    [ ("pe_source", "peSource", "PE（来源口径）", "#7EC8E3"), ("pe_ttm", "peTtm", "PE-TTM", "#55A4FF"), ("pe_lyr", "peLyr", "PE 静态", "#AD98C9"),
      ("pb", "pb", "PB", "#C8AD78"), ("ps_ttm", "psTtm", "PS-TTM", "#819BAC"),
      ("dividend_yield", "dividendYield", "股息率", "#69B7AE"), ("composite", "compositePercentile", "综合估值", "#E4E8EF") ];

    private void EnterOverlay()
    {
        ready = false;
        try
        {
            // Composite is the response identity; each overlay retains its own field.
            foreach (ComboBoxItem item in metric.Items)
                if ((string)item.Tag == "compositePercentile") metric.SelectedItem = item;
            foreach (ComboBoxItem item in chartMode.Items)
                if ((string)item.Tag == "comparison") chartMode.SelectedItem = item;
        }
        finally { ready = true; }
        LoadIndex(code);
    }
    private JsonElement chartResponse;
    // Build once per response, not two full-history scans per regime per frame.
    private JsonElement[]? indexedRows;
    private readonly Dictionary<string, int> dateIndex = new(StringComparer.Ordinal);
    // Kept in the live visual tree: exporting never reparents the interactive plot.
    private readonly StackPanel imageSurface = new() { Spacing = 8 };
    private readonly TextBlock imageTitle = new() { FontSize = 22, TextWrapping = TextWrapping.Wrap, Margin = new Thickness(16, 12, 16, 0), Visibility = Visibility.Collapsed };
    private readonly TextBlock imageCaption = new() { FontSize = 14, TextWrapping = TextWrapping.Wrap, Margin = new Thickness(16, 0, 16, 12), Visibility = Visibility.Collapsed };
    private bool exportingImage;
    private bool fillAreas = true, showStrip = true, showGaps = true, showExtrema = true, logScale, naturalAxis, lightTheme;
    private int locatedSegment = -1;
    private const string ChartStatePath = @"E:\观澜指数估值软件\guanlan\runtime\daily-chart-settings.json";
    private static readonly ChartSettingsStore SettingsStore = new(ChartStatePath);
    private ChartViewSettings viewSettings = new();
    public static void FlushSettings() => SettingsStore.Flush();
    private string SourceMetric => SelectedTag(metric) switch { "peSource" => "pe_source", "peTtm" => "pe_ttm", "peLyr" => "pe_lyr", "psTtm" => "ps_ttm",
        "dividendYield" => "dividend_yield", "compositePercentile" => "composite", "closePrice" => "close", _ => "pb" };

    private void InitializeProfessionalChart(StackPanel root, CommandBar toolbar)
    {
        var methodPanel = new StackPanel { Spacing = 16, Width = 360 };
        methodPanel.Children.Add(methodHeading);
        methodPanel.Children.Add(methodDate);
        methodPanel.Children.Add(methodValues);
        methodPanel.Children.Add(methodVerdict);
        var methodHelp = new AppBarButton { Label = "估值方法", Icon = new SymbolIcon(Symbol.Help), DynamicOverflowOrder = 1 };
        methodPanel.Children.Add(methodDetails);
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetAutomationId(methodHelp, "ResearchMethodButton");
        methodHelp.Flyout = new Flyout { Content = new ScrollViewer { MaxHeight = 360,
            MaxWidth = 520, Content = methodPanel } };
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetAutomationId(methodHeading, "ResearchPrimaryMethod");
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetAutomationId(methodVerdict, "ResearchLatestVerdict");
        AddItems(chartMode, [("原始数值", "raw"), ("估值百分位", "percentile"), ("动态估值带", "valuation_band"),
            ("指数与估值", "price_state"), ("多指标对比", "comparison")]);
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetAutomationId(chartMode,"HistoryChartMode");
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetAutomationId(metric,"HistoryChartMetric");
        toolbar.PrimaryCommands.Insert(1, new AppBarElementContainer { Content = chartMode });
        ReadSettings(); // Restore before constructing checkable menu items.
        var overlayButton = new AppBarButton { Label = "叠加指标", Icon = new SymbolIcon(Symbol.Add), DynamicOverflowOrder = 2 };
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetAutomationId(overlayButton, "HistoryOverlayMetrics");
        var overlayMenu = new MenuFlyout();
        var defaults = new MenuFlyoutItem { Text = "点位 + PE-TTM + PB" };
        defaults.Click += (_, _) =>
        {
            foreach (var entry in OverlayMetrics) hiddenSeries.Add(entry.Key);
            hiddenSeries.Remove("pe_ttm"); hiddenSeries.Remove("pb"); hiddenSeries.Remove("closePrice");
            EnterOverlay(); SaveSettings();
        };
        overlayMenu.Items.Add(defaults);
        overlayMenu.Items.Add(new MenuFlyoutSeparator());
        foreach (var pair in new[] { (Key: "closePrice", Label: "指数点位（右轴）") }
            .Concat(OverlayMetrics.Select(m => (m.Key, Label: m.Label + "（分位）"))))
        {
            var choice = new ToggleMenuFlyoutItem { Text = pair.Label };
            overlayMenu.Opening += (_, _) => choice.IsChecked = !hiddenSeries.Contains(pair.Key);
            choice.Click += (_, _) =>
            {
                if (choice.IsChecked) hiddenSeries.Remove(pair.Key); else hiddenSeries.Add(pair.Key);
                if (SelectedTag(chartMode) == "comparison") RequestDraw(); else EnterOverlay();
                SaveSettings();
            };
            overlayMenu.Items.Add(choice);
        }
        overlayButton.Flyout = overlayMenu;
        toolbar.PrimaryCommands.Add(overlayButton);
        toolbar.SecondaryCommands.Add(methodHelp);
        chartMode.SelectionChanged += (_, _) => { if (ready) LoadIndex(code); };
        InitializeSnapshot();
        root.Children.Insert(root.Children.IndexOf(plot) + 1, snapshotGrid);
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetAutomationId(bandCoverage, "HistoryBandCoverage");
        bandCoverage.Click += (_, _) => LocateAvailableData();
        // Keep provenance and calculation diagnostics reachable, but outside
        // the primary reading path. No evidence or restriction is discarded.
        var evidence = new StackPanel { Spacing = 12, MaxWidth = 1000, HorizontalAlignment = HorizontalAlignment.Left };
        root.Children.Remove(status);
        evidence.Children.Add(latestObservationText);
        evidence.Children.Add(summary);
        evidence.Children.Add(status);
        evidence.Children.Add(latestObservationDetails);
        evidence.Children.Add(latestMetricsDetails);
        evidence.Children.Add(bandCoverage);
        evidence.Children.Add(metricCoverageBody);
        evidence.Children.Add(selectedPointDetails);
        latestObservationExpander.Content = evidence;
        root.Children.Add(latestObservationExpander);
        latestObservationText.FontSize = 16;
        latestObservationText.Foreground = Secondary;
        readout.FontSize = 13;
        readout.Foreground = Secondary;
        root.Children.Insert(root.Children.IndexOf(readout) + 1, restoreHistory);
        summary.FontSize = 15;
        summary.Foreground = Secondary;
        regimeSummary.FontSize = 14;
        regimeSummary.Foreground = Secondary;
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetAutomationId(latestObservationText, "LatestLocalObservation");
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetAutomationId(summary, "HistoricalWindowSummary");
        int at = root.Children.IndexOf(plot) + 1;
        root.Children.Insert(at++, regimeStrip); root.Children.Insert(at++, regimeSummary);
        regimeStatisticsExpander.Content = statisticsBody;
        root.Children.Add(regimeStatisticsExpander);
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetAutomationId(statisticsBody, "HistoryRegimeStatistics");
        int plotIndex = root.Children.IndexOf(plot);
        root.Children.Remove(plot);
        imageSurface.Children.Add(imageTitle);
        imageSurface.Children.Add(plot);
        imageSurface.Children.Add(imageCaption);
        root.Children.Insert(plotIndex, imageSurface);
        root.Children.Insert(at++, rangeNavigator);
        rangeNavigator.RangeChanged += (first, last) =>
        {
            if (rows.Length == 0) return;
            left = Math.Clamp(first, 0, rows.Length - 1);
            right = Math.Clamp(last, left, rows.Length - 1);
            RequestDraw();
        };
        var commands = new CommandBar { DefaultLabelPosition = CommandBarDefaultLabelPosition.Right, HorizontalAlignment = HorizontalAlignment.Left };
        void Command(string automationId, string label, Action action)
        {
            var button = new AppBarButton { Label = label };
            Microsoft.UI.Xaml.Automation.AutomationProperties.SetAutomationId(button, automationId);
            Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(button, label);
            button.Click += (_, _) => action();
            commands.SecondaryCommands.Add(button);
        }
        var legend = new AppBarButton { Label = "图例 / 显示", Icon = new SymbolIcon(Symbol.List) };
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetAutomationId(legend, "HistoryChartLegend");
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(legend, "图例与显示设置");
        var menu = new MenuFlyout();
        void Toggle(string label, bool initial, Action<bool> action)
        { var item = new ToggleMenuFlyoutItem { Text = label, IsChecked = initial }; item.Click += (_, _) => { action(item.IsChecked); Draw(); SaveSettings(); }; menu.Items.Add(item); }
        Toggle("估值区域填充", fillAreas, value => fillAreas = value);
        Toggle("历史估值状态带", showStrip, value => showStrip = value);
        Toggle("显示数据缺口", showGaps, value => showGaps = value);
        Toggle("显示主序列极值", showExtrema, value => showExtrema = value);
        Toggle("对数坐标（原始值 / 点位）", logScale, value => logScale = value);
        Toggle("自然日轴（默认交易日轴）", naturalAxis, value => naturalAxis = value);
        Toggle("浅色图表", lightTheme, value => lightTheme = value);
        foreach (var key in ChartLegendSeries.All)
        { var current = key; Toggle(ChartLegendSeries.Label(key), !hiddenSeries.Contains(key), value => { if (value) hiddenSeries.Remove(current); else hiddenSeries.Add(current); }); }
        legend.Flyout = menu; commands.PrimaryCommands.Add(legend);
        var locateData = new AppBarButton { Label = "定位有效数据", Icon = new SymbolIcon(Symbol.Find) };
        locateData.Click += (_, _) => LocateAvailableData();
        commands.PrimaryCommands.Add(locateData);
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetAutomationId(locateData, "LocateAvailableChartData");
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetAutomationId(regimeFilterBox, "HistoryRegimeFilter");
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(regimeFilterBox, "估值阶段筛选");
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetAutomationId(regimeSummary, "HistoryRegimeSummary");
        commands.PrimaryCommands.Add(new AppBarElementContainer { Content = regimeFilterBox });
        regimeFilterBox.SelectionChanged += (_, _) =>
        {
            if (rebuildingRegimeFilter || regimeFilterBox.SelectedIndex < 0) return;
            regimeFilter = regimeFilterBox.SelectedIndex; locatedSegment = -1;
            Draw(); SaveSettings();
        };
        Command("LocateLatestMatchingRegime", "定位最近匹配阶段", () => LocateFilteredRegime(0));
        Command("LocatePreviousMatchingRegime", "上个匹配阶段", () => LocateFilteredRegime(-1));
        Command("LocateNextMatchingRegime", "下个匹配阶段", () => LocateFilteredRegime(1));
        Command("LocateLatestLowRegime", "最近低估", () => LocateRegime(false, 0));
        Command("LocateLatestHighRegime", "最近高估", () => LocateRegime(true, 0));
        Command("LocatePreviousLowRegime", "上个低估区间", () => LocateRegime(false, -1));
        Command("LocateNextLowRegime", "下个低估区间", () => LocateRegime(false, 1));
        Command("LocatePreviousHighRegime", "上个高估区间", () => LocateRegime(true, -1));
        Command("LocateNextHighRegime", "下个高估区间", () => LocateRegime(true, 1));
        Command("ExportHistoryChartCsv", "导出当前日频 CSV", () => ExportData());
        Command("ExportHistoryChartPng", "导出图表 PNG", () => ExportImage());
        foreach (var months in new[] { 1, 3, 6 })
        {
            int m = months;
            Command($"HistoryRange{m}Months", $"近{m}月", () => SetStart(DateTime.Today.AddMonths(-m)));
        }
        Command("HistoryRangeYearToDate", "今年以来", () => SetStart(new DateTime(DateTime.Today.Year, 1, 1)));
        // Secondary chart controls remain available without competing with
        // the metric, mode and date range in the default research surface.
        advancedSettings.Children.Add(commands);
        plot.DoubleTapped += (_, e) => { RestoreFullHistory(); e.Handled = true; };
        plot.ManipulationMode = ManipulationModes.TranslateX | ManipulationModes.Scale;
        plot.ManipulationStarted += (_, e) =>
        {
            if (rows.Length < 2 || right < left) return;
            CancelMouseDrag();
            touchGesture = CreateViewportGesture(e.Position.X);
            touchContext = new(requestVersion, naturalAxis, PlotWidth);
            HidePointer(); e.Handled = true;
        };
        plot.ManipulationDelta += (_, e) =>
        {
            if (touchGesture is null) return;
            if (!touchContext.Matches(requestVersion, naturalAxis, PlotWidth))
            { touchGesture = null; e.Complete(); e.Handled = true; return; }
            var next = touchGesture.Resolve(e.Cumulative.Scale, e.Cumulative.Translation.X);
            if (next.Left != left || next.Right != right)
            {
                left = next.Left; right = next.Right; RequestDraw();
            }
            e.Handled = true;
        };
        plot.ManipulationCompleted += (_, _) => touchGesture = null;
        plot.Tapped += (_, e) =>
        {
            if (rows.Length == 0 || right < left) return;
            int i = NearestIndex(e.GetPosition(plot).X);
            UpdateStructuredTooltip(rows[i]);
            PopulatePointSurface(rows[i], selectedPointDetails, pinned: true);
            vertical.X1 = vertical.X2 = ChartX(i); vertical.Y1 = 20; vertical.Y2 = 370; vertical.Visibility = Visibility.Visible;
            PositionTooltip(ChartX(i));
        };
    }

    private void SetStart(DateTime start)
    { LoadIndex(code, start.ToString("yyyy-MM-dd"), null, true); }
    private double ChartX(int i)
    {
        if (!naturalAxis || left == right) return X(i);
        return 65 + dateCache.Fraction(i, left, right) * PlotWidth;
    }
    private int NearestIndex(double x)
        => ChartPointLocator.Nearest(x, left, right, ChartX);
    private bool PercentAxis => SelectedTag(chartMode) is "percentile" or "comparison";
    private double ChartY(double value) => Y(logScale && !PercentAxis ? Math.Log10(Math.Max(value, 1e-12)) : value);
    private static SolidColorBrush Hex(string color)
        => new(Windows.UI.Color.FromArgb(255, Convert.ToByte(color[1..3],16), Convert.ToByte(color[3..5],16), Convert.ToByte(color[5..7],16)));
    private JsonElement[] Levels => chartResponse.ValueKind == JsonValueKind.Object
        ? chartResponse.GetProperty("thresholdConfig").GetProperty("levels").EnumerateArray().ToArray() : [];
    private SolidColorBrush LevelBrush(string label) => Levels.FirstOrDefault(r => Text(r,"label")==label) is var level && level.ValueKind == JsonValueKind.Object
        ? Hex(Text(level,"color")) : Secondary;
    private double? Nested(JsonElement row,string objectKey,string field)
        => row.TryGetProperty(objectKey,out var obj) && obj.ValueKind==JsonValueKind.Object ? Number(obj,field) : null;
    private double? ModeValue(JsonElement row) => SelectedTag(chartMode) switch
    { "percentile" => Number(row,"percentile"), "comparison" => Number(row,"compositePercentile"),
      "valuation_band" or "price_state" => Number(row,"closePrice"), _ => Number(row,"metricValue") };

    /// <summary>Latest observed facts are separate from the selected historical calculation window.</summary>
    private void UpdateLatestObservation(JsonElement response)
    {
        UpdateLatestMetrics(response);
        if (!response.TryGetProperty("latestObservation", out var observed) || observed.ValueKind != JsonValueKind.Object)
        {
            latestObservationText.Text = "暂无本机最新观测";
            latestObservationDetails.Text = "未取得带日期的数据，不使用历史区间末日冒充最新值。";
            return;
        }
        string field = SelectedTag(metric);
        string unit = field == "dividendYield" ? "%" : field is "closePrice" or "compositePercentile" ? "" : "x";
        string metricText = field == "compositePercentile" ? "综合估值见下方查询区间" :
            $"{((ComboBoxItem)metric.SelectedItem).Content} {Format(observed, field, unit)}";
        latestObservationText.Text = $"本机最新观测 · {Text(observed, "tradeDate")}   点位 {Format(observed, "closePrice")}   {metricText}";
        var reasons = observed.TryGetProperty("missingReason", out var reason) && reason.ValueKind == JsonValueKind.Object
            ? string.Join("；", reason.EnumerateObject().Select(p => p.Value.GetString()).Where(v => !string.IsNullOrWhiteSpace(v)).Distinct()) : "";
        latestObservationDetails.Text = $"更新时间：{Text(observed, "updatedAt")}\n" +
            $"{reasons}\n本机最后记录，不代表实时行情；估值百分位按下方查询区间和统计口径计算。";
    }

    private void DrawProfessional()
    {
        if (!ReferenceEquals(indexedRows, rows))
        {
            dateIndex.Clear();
            for (int i = 0; i < rows.Length; i++) dateIndex[Text(rows[i], "tradeDate")] = i;
            indexedRows = rows;
        }
        plot.Children.Clear(); regimeStrip.Children.Clear();
        if (!ready || rows.Length == 0 || right < left || plot.ActualWidth < 120) return;
        string mode = SelectedTag(chartMode);
        bandCoverage.Visibility = mode == "valuation_band" ? Visibility.Visible : Visibility.Collapsed;
        if (mode == "valuation_band")
        {
            var available = rows.Where(HasModeData).ToArray();
            bandCoverage.IsEnabled = available.Length > 0;
            bandCoverage.Content = available.Length > 0
                ? $"估值带 {available.Length:N0}/{rows.Length:N0} 天 · {Text(available[0], "tradeDate")} — {Text(available[^1], "tradeDate")} · 定位查看"
                : "当前查询暂无可折算的估值带；点位线仅供参考";
        }
        plot.Background = Hex(PlotPalette.Background);
        vertical.Stroke = PlotBrush(Primary);
        horizontal.Stroke = PlotBrush(Secondary);
        summary.Foreground = regimeSummary.Foreground = latestObservationText.Foreground = latestObservationDetails.Foreground = Primary;
        regimeStatisticsText.Foreground = Primary;
        tooltip.Background = Hex(PlotPalette.Tooltip);
        var values = new List<double>();
        for(int i=left;i<=right;i++)
        {
            if(ModeValue(rows[i]) is { } v && (!logScale || PercentAxis || v>0)) values.Add(v);
            if(mode=="valuation_band" && ChartBandRuns.Read(i, rows[i]) is {} band)
                values.AddRange([band.Q10, band.Q30, band.Q50, band.Q70, band.Q90]);
            if(mode=="comparison") foreach(var key in OverlayMetrics.Select(m => m.Key))
                if(!hiddenSeries.Contains(key) && Nested(rows[i],"percentiles",key) is {} comparisonValue) values.Add(comparisonValue);
            if(mode=="comparison" && !hiddenSeries.Contains("closePrice") && Number(rows[i],"closePrice") is not null) values.Add(0);
        }
        min = PercentAxis ? 0 : values.Count>0 ? values.Min() : 0;
        max = PercentAxis ? 100 : values.Count>0 ? values.Max() : 1;
        if(logScale && !PercentAxis) { min=Math.Log10(Math.Max(min,1e-12)); max=Math.Log10(Math.Max(max,1e-12)); }
        (min, max) = ChartNumericRange.ExpandConstant(min, max, logScale && !PercentAxis);
        if(!PercentAxis) { double pad=(max-min)*.06; min-=pad; max+=pad; }
        // No numeric scale or valuation-coloured regions without observations.
        // Dates and original daily tooltips remain available for diagnosis.
        if(values.Count > 0)
        {
        if(PercentAxis && fillAreas)
        {
            double floor=0;
            foreach(var level in Levels)
            {
                double ceiling=Number(level,"ceiling")??100;
                var box=new Rectangle { Width=PlotWidth,Height=Y(floor)-Y(ceiling),Fill=LevelBrush(Text(level,"label")),Opacity=.12,IsHitTestVisible=false };
                Canvas.SetLeft(box,65); Canvas.SetTop(box,Y(ceiling)); plot.Children.Add(box);
                Label(Text(level,"label"),70,Y(ceiling)+2,Secondary,11); floor=ceiling;
            }
        }
        if(mode=="valuation_band" && fillAreas) DrawBandAreas();
        for(int t=0;t<=4;t++)
        {
            double v=min+(max-min)*t/4, shown=logScale&&!PercentAxis?Math.Pow(10,v):v;
            plot.Children.Add(new Line { X1=65,X2=65+PlotWidth,Y1=Y(v),Y2=Y(v),Stroke=Secondary,Opacity=.18 });
            double tickStep = logScale && !PercentAxis ? (Math.Pow(10, max) - Math.Pow(10, min)) / 4 : (max - min) / 4;
            int digits = PercentAxis ? 1 : Math.Clamp((int)Math.Ceiling(-Math.Log10(Math.Max(tickStep, 1e-12))) + 1, 1, 6);
            Label(shown.ToString($"N{digits}")+(PercentAxis?"%":""),0,Y(v)-8,Secondary,11);
        }
        if(mode=="comparison")
        {
            foreach (var m in OverlayMetrics)
                if(!hiddenSeries.Contains(m.Key)) Curve(r=>m.Key=="composite"?Number(r,m.Field):Nested(r,"percentiles",m.Key),Hex(m.Color),m.Key=="composite"?2.3:1.3);
            DrawOverlayPrice();
            var legendRow = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 8 };
            foreach (var entry in new[] { (Key: "closePrice", Label: "点位 · 右轴", Color: "#E4E8EF") }
                .Concat(OverlayMetrics.Select(m => (m.Key, m.Label, m.Color))).Where(m => !hiddenSeries.Contains(m.Key)
                    && Enumerable.Range(left, right-left+1).Any(i => m.Key == "closePrice"
                        ? Number(rows[i], "closePrice") is not null
                        : m.Key == "composite" ? Number(rows[i], "compositePercentile") is not null
                        : Nested(rows[i], "percentiles", m.Key) is not null)))
            {
                var button = new Button { Content = entry.Label, Foreground = PlotBrush(Hex(entry.Color)), Background = Hex(PlotPalette.Tooltip),
                    FontSize = 12, Padding = new Thickness(5,0,5,0), MinHeight = 18 };
                button.Click += (_, _) => { hiddenSeries.Add(entry.Key); RequestDraw(); SaveSettings(); };
                legendRow.Children.Add(button);
            }
            Canvas.SetLeft(legendRow,65); Canvas.SetTop(legendRow,0); plot.Children.Add(legendRow);
        }
        else if(mode=="price_state") DrawStateLine();
        else if(!hiddenSeries.Contains("closePrice") || mode is not "valuation_band") Curve(ModeValue,Accent,2);
        if(mode=="valuation_band")
            foreach(var q in new[]{"q10","q30","q50","q70","q90"}) if(!hiddenSeries.Contains(q)) Curve(r=>ChartBandRuns.Value(r,q),q=="q50"?Primary:Secondary,q=="q50"?1.7:.8);
        }
        else
        {
            bool elsewhere = rows.Any(HasModeData);
            bool rawAvailable = Enumerable.Range(left, right-left+1).Any(i => HasRawMetric(rows[i]));
            double samples = Enumerable.Range(left, right-left+1)
                .Select(i => Nested(rows[i], "sampleCounts", Text(chartResponse, "metric")) ?? 0).DefaultIfEmpty().Max();
            double minimum = Nested(chartResponse, "thresholdConfig", "minSamples") ?? 0;
            var emptyState = ChartEmptyState.Resolve(rawAvailable, elsewhere, samples, minimum,
                Text(chartResponse, "calculationMode"), SelectedTag(chartMode));
            var empty = new StackPanel { Spacing = 12, MaxWidth = Math.Max(160, PlotWidth - 40) };
            empty.Children.Add(new TextBlock { Text = emptyState.Title,
                FontSize = 20, Foreground = PlotBrush(Primary), TextWrapping = TextWrapping.Wrap });
            empty.Children.Add(new TextBlock { Text = emptyState.Detail,
                FontSize = 15, Foreground = PlotBrush(Secondary), TextWrapping = TextWrapping.Wrap });
            var action = new Button { Content = emptyState.Action };
            Microsoft.UI.Xaml.Automation.AutomationProperties.SetAutomationId(action, "HistoryChartEmptyAction");
            action.Click += (_, _) =>
            {
                if(emptyState.ActionKind == "current")
                {
                    ready = false;
                    perspective.SelectedIndex = Enumerable.Range(0, perspective.Items.Count)
                        .First(i => ((ComboBoxItem)perspective.Items[i]).Tag?.ToString() == "current");
                    ready = true; LoadIndex(code); return;
                }
                if(emptyState.ActionKind == "raw")
                {
                    // Preserve metric and date range; switch only the derived display mode.
                    ready = false; chartMode.SelectedIndex = 0; ready = true;
                    LoadIndex(code); return;
                }
                if(emptyState.ActionKind == "locate") { LocateAvailableData(); return; }
                // Change both selectors atomically so no intermediate query
                // mixes a price metric with a valuation-only chart mode.
                ready = false; metric.SelectedIndex = 0; chartMode.SelectedIndex = 0; ready = true;
                LoadIndex(code);
            };
            empty.Children.Add(action);
            Canvas.SetLeft(empty, 85); Canvas.SetTop(empty, 120); plot.Children.Add(empty);
        }
        var tickDates = Enumerable.Range(left, right-left+1)
            .Select(i => dateCache[i]).ToArray();
        var tickPositions = Enumerable.Range(left, right-left+1).Select(ChartX).ToArray();
        foreach (var tick in GuanlanDesktop.Services.ResearchDateTicks.Build(tickDates, tickPositions))
            Label(tick.Label, tick.Left, 384, Secondary, 11);
        // Summary follows the visible range, not the end of the fetched series.
        // Latest source observation remains separately available in source details.
        var latest=rows[right];
        summary.Text=$"区间末日 {Text(latest,"tradeDate")}   点位 {Format(latest,"closePrice")}   {((ComboBoxItem)metric.SelectedItem).Content} {Format(latest,"metricValue")}   分位 {Format(latest,"percentile","%")}   {Text(latest,"valuationDetailLevel")}\n"+
            $"{((ComboBoxItem)horizon.SelectedItem).Content} · {((ComboBoxItem)perspective.SelectedItem).Content}";
        readout.Text=$"日线 · {Text(rows[left],"tradeDate")} — {Text(rows[right],"tradeDate")} · {right-left+1:N0} 个交易日";
        restoreHistory.Visibility = left == right && rows.Length > 1 ? Visibility.Visible : Visibility.Collapsed;
        if (left == right) readout.Text = $"日线 · {Text(rows[left],"tradeDate")} · 单个交易日";
        if (SourceMetric == "close")
            summary.Text=$"区间末日 {Text(latest,"tradeDate")} · 收盘 {Format(latest,"closePrice")} 点" +
                (mode == "price_state" ? $" · 综合估值分位 {Format(latest,"statePercentile","%")} · {Text(latest,"valuationDetailLevel")}" : " · 原始点位走势");
        if (IsRawObservation)
            summary.Text = "区间末日 " + RawObservationReadout(latest) + " · 原始日频数据";
        // Axis meaning is contextual help, not repeated prose above the chart.
        ToolTipService.SetToolTip(summary, mode == "comparison"
            ? "左轴：估值昂贵百分位，0%便宜、100%昂贵；股息率已反向。右轴：指数点位。"
            : "折线颜色表示估值状态，不表示涨跌状态。");
        if(mode=="comparison") summary.Text=$"估值分位（左） / 点位（右） · {((ComboBoxItem)perspective.SelectedItem).Content}";
        if(mode=="valuation_band") summary.Text += "\n" + BandPositionText(latest);
        if (SourceMetric == "composite" || mode is "price_state" or "comparison")
        {
            var coverage = Number(latest, "weightCoverage");
            summary.Text += "\n已接入估值分量 · 模型权重覆盖 " +
                (coverage.HasValue ? $"{coverage.Value * 100:F0}%" : "—") + " · 非完整基本面评估";
        }
        UpdateSnapshot(latest);
        DrawDataGaps();
        DrawExtrema();
        DrawRegimes();
        rangeNavigator.SetRange(rows.Length, left, right, Text(rows[left], "tradeDate"), Text(rows[right], "tradeDate"));
        HidePointer(); plot.Children.Add(vertical); plot.Children.Add(horizontal); plot.Children.Add(tooltip);
    }

    /// <summary>Independent price scale mapped into the same plot rectangle;
    /// this is geometry only, never a price percentile or valuation input.</summary>
    private void DrawOverlayPrice()
    {
        if (hiddenSeries.Contains("closePrice")) return;
        var prices = rows.Skip(left).Take(right-left+1).Select(r => Number(r,"closePrice"))
            .Where(v => v is not null).Select(v => v!.Value).ToArray();
        if (prices.Length == 0) return;
        double low = prices.Min(), high = prices.Max();
        double pad = Math.Max((high-low)*.06, Math.Max(Math.Abs(high)*.001,.01));
        low -= pad; high += pad;
        Curve(r => Number(r,"closePrice") is {} price ? (price-low)/(high-low)*100 : null, Primary, 2);
        for (int t=0;t<=4;t++)
            Label((low+(high-low)*t/4).ToString("N0"), 65+PlotWidth+8,Y(t*25)-8,Primary,11);
        Label("点位",65+PlotWidth+8,0,Secondary,11);
    }

    private void Curve(Func<JsonElement,double?> selector,Brush brush,double thickness)
    {
        brush = PlotBrush(brush);
        Polyline? line=null;
        void Finish()
        {
            // Populate geometry off the live visual tree. Adding each point to
            // an attached shape needlessly invalidates layout thousands of times.
            if (line is not null) plot.Children.Add(line);
            // A one-day run has no line segment. Keep that real observation
            // visible instead of silently losing isolated values between gaps.
            if (line is not null && line.Points.Count == 1)
            {
                var point = line.Points[0];
                var dot = new Ellipse { Width = 5, Height = 5, Fill = brush, IsHitTestVisible = false };
                Canvas.SetLeft(dot, point.X - 2.5); Canvas.SetTop(dot, point.Y - 2.5);
                plot.Children.Add(dot);
            }
            line = null;
        }
        for(int i=left;i<=right;i++)
        {
            if (calendarBreaks.Contains(i)) Finish();
            var value=selector(rows[i]); if(value is null || logScale&&!PercentAxis&&value<=0) {Finish();continue;}
            if(line is null) { line=new Polyline {Stroke=brush,StrokeThickness=thickness,IsHitTestVisible=false}; }
            line.Points.Add(new Point(ChartX(i),ChartY(value.Value)));
        }
        Finish();
    }

    private bool HasModeData(JsonElement row) => SelectedTag(chartMode) switch
    {
        "valuation_band" => Number(row, "closePrice") is > 0 && ChartBandRuns.Read(0, row) is not null,
        "price_state" => Number(row, "closePrice") is not null && Number(row, "statePercentile") is not null,
        "comparison" => (!hiddenSeries.Contains("closePrice") && Number(row,"closePrice") is not null) || OverlayMetrics
            .Any(m => !hiddenSeries.Contains(m.Key) && (m.Key == "composite" ? Number(row, m.Field) : Nested(row, "percentiles", m.Key)) is not null),
        _ => ModeValue(row) is { } value && (!logScale || PercentAxis || value > 0)
    };

    private void LocateAvailableData()
    {
        int first = Array.FindIndex(rows, HasModeData), last = Array.FindLastIndex(rows, HasModeData);
        if (first < 0) { status.Text = "当前区间暂无有效数据，详见数据状态"; return; }
        left = first; right = last;
        Draw(); SaveSettings();
    }

    /// <summary>
    /// Extrema are taken from original visible daily rows, never rendered geometry.
    /// Band mode marks actual close, comparison marks the visible composite only.
    /// Ties select the earliest date; a flat/single-point series gets one marker.
    /// </summary>
    private void DrawExtrema()
    {
        string mode = SelectedTag(chartMode);
        if (!showExtrema || mode == "valuation_band" && hiddenSeries.Contains("closePrice")
            || mode == "comparison" && hiddenSeries.Contains("composite")) return;
        int low = -1, high = -1;
        double lowValue = double.PositiveInfinity, highValue = double.NegativeInfinity;
        for (int i = left; i <= right; i++)
        {
            if (ModeValue(rows[i]) is not { } value || !double.IsFinite(value)
                || logScale && !PercentAxis && value <= 0) continue;
            if (value < lowValue) { lowValue = value; low = i; }
            if (value > highValue) { highValue = value; high = i; }
        }
        if (low < 0) return;
        string unit = PercentAxis || SelectedTag(metric) == "dividendYield" && mode == "raw" ? "%"
            : mode == "raw" && SelectedTag(metric) != "closePrice" ? "x" : "点";
        if (mode == "raw" && SelectedTag(metric) == "compositePercentile") unit = "%";
        void Mark(int index, double value, string kind, bool above)
        {
            double x = ChartX(index), y = ChartY(value);
            var dot = new Ellipse { Width = 7, Height = 7, Fill = plot.Background,
                Stroke = PlotBrush(Primary), StrokeThickness = 1.5, IsHitTestVisible = false };
            Canvas.SetLeft(dot, x - 3.5); Canvas.SetTop(dot, y - 3.5); plot.Children.Add(dot);
            var label = new TextBlock { Text = $"{kind} {value:N4}{unit} · {Text(rows[index], "tradeDate")}",
                Foreground = PlotBrush(Primary), FontSize = 12, IsHitTestVisible = false };
            label.Measure(new Windows.Foundation.Size(double.PositiveInfinity, double.PositiveInfinity));
            Canvas.SetLeft(label, Math.Clamp(x - label.DesiredSize.Width / 2, 65,
                Math.Max(65, 65 + PlotWidth - label.DesiredSize.Width)));
            Canvas.SetTop(label, Math.Clamp(above ? y - 25 : y + 9, 1, 360));
            Microsoft.UI.Xaml.Automation.AutomationProperties.SetAutomationId(label,
                above ? "ChartViewportMaximum" : "ChartViewportMinimum");
            plot.Children.Add(label);
        }
        Mark(high, highValue, lowValue == highValue ? "区间最高 / 最低" : "区间最高", true);
        if (lowValue != highValue) Mark(low, lowValue, "区间最低", false);
    }

    private bool HasRawMetric(JsonElement row)
        => SelectedTag(metric) != "compositePercentile" && Number(row, "metricValue") is { } value
            && double.IsFinite(value) && value > 0;

    private void DrawDataGaps()
    {
        if (!showGaps) return;
        int calendarGapCount = 0;
        foreach (int boundary in calendarBreaks.Order())
        {
            if (boundary <= left || boundary > right) continue;
            calendarGapCount++;
            double x = (ChartX(boundary - 1) + ChartX(boundary)) / 2;
            // Neutral gap marks are not valuation signals. Keep them subordinate
            // to the curves, and reveal the bounding dates only on request.
            var guide = new Line { X1 = x, X2 = x, Y1 = 20, Y2 = 370,
                Stroke = Secondary, StrokeThickness = 1, Opacity = .25,
                StrokeDashArray = new DoubleCollection { 2, 4 }, IsHitTestVisible = false };
            plot.Children.Add(guide);
            string description = $"行情缺口：{Text(rows[boundary - 1], "tradeDate")} 与 {Text(rows[boundary], "tradeDate")} 之间缺少交易日行情";
            var marker = new Border { Width = 12, Height = 10, Background = Secondary, Opacity = .65 };
            ToolTipService.SetToolTip(marker, description);
            Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(marker, description);
            Canvas.SetLeft(marker, x - 6); Canvas.SetTop(marker, 403); plot.Children.Add(marker);
        }
        for (int i = left; i <= right; i++)
        {
            if (HasModeData(rows[i])) continue;
            int end = i;
            while (end < right && !HasModeData(rows[end + 1])) end++;
            double a = i == left ? 65 : (ChartX(i - 1) + ChartX(i)) / 2;
            double b = end == right ? 65 + PlotWidth : (ChartX(end) + ChartX(end + 1)) / 2;
            var mark = new Rectangle { Width = Math.Max(1, b - a), Height = 4, Fill = Secondary, Opacity = .5, IsHitTestVisible = false };
            Canvas.SetLeft(mark, a); Canvas.SetTop(mark, 408); plot.Children.Add(mark);
            i = end; // One shape per contiguous gap, not thousands of daily rectangles.
        }
        var coverage = GuanlanDesktop.Services.ResearchChartAvailability.Count(
            Enumerable.Range(left, right-left+1).Select(i => (HasModeData(rows[i]), HasRawMetric(rows[i]))));
        ToolTipService.SetToolTip(readout, coverage.Label + "；灰条表示当前模式未就绪" +
            (calendarGapCount > 0 ? $"；可视区间有 {calendarGapCount} 处行情缺口" : ""));
    }
    private void DrawBandAreas()
    {
        var runs = ChartBandRuns.Build(left, right,
            i => ChartBandRuns.Read(i, rows[i]), calendarBreaks.Contains);
        double Boundary(ChartBandSample day, int edge) => edge switch
        {
            0 => 370, 1 => ChartY(day.Q10), 2 => ChartY(day.Q30),
            3 => ChartY(day.Q70), 4 => ChartY(day.Q90), _ => 20
        };
        for(int region=0;region<5;region++)
        {
            foreach (var run in runs)
            {
                var polygon = new Polygon { Fill=LevelBrush(Text(Levels[region],"label")),
                    Opacity=.12, IsHitTestVisible=false };
                foreach (var day in run)
                    polygon.Points.Add(new Point(ChartX(day.Index), Boundary(day, region)));
                for (int j = run.Count - 1; j >= 0; j--)
                    polygon.Points.Add(new Point(ChartX(run[j].Index), Boundary(run[j], region + 1)));
                plot.Children.Add(polygon);
            }
        }
    }
    private void DrawStateLine()
    {
        bool ValidPrice(int i) => Number(rows[i], "closePrice") is { } value && value > 0;
        var runs = ChartStateRuns.Build(left, right,
            ValidPrice,
            i => Text(rows[i], "valuationLevel"), i => calendarBreaks.Contains(i));
        foreach (var run in runs)
        {
            var line = new Polyline { Stroke = LevelBrush(run.Level), StrokeThickness = 2,
                IsHitTestVisible = false };
            for (int i = run.Start; i <= run.End; i++)
                line.Points.Add(new Point(ChartX(i), ChartY(Number(rows[i], "closePrice")!.Value)));
            plot.Children.Add(line);
        }
        // Edge runs alone omit single-day observations, including those bounded
        // by calendar gaps. Draw actual isolated values, never gap placeholders.
        foreach (int i in ChartStateRuns.IsolatedPoints(left, right, ValidPrice, calendarBreaks.Contains))
        {
            var dot = new Ellipse { Width = 5, Height = 5,
                Fill = LevelBrush(Text(rows[i], "valuationLevel")), IsHitTestVisible = false };
            Canvas.SetLeft(dot, ChartX(i) - 2.5);
            Canvas.SetTop(dot, ChartY(Number(rows[i], "closePrice")!.Value) - 2.5);
            plot.Children.Add(dot);
        }
    }
    private void DrawRegimes()
    {
        // A raw observation is not a valuation-state chart. Keep controls available
        // in settings, but do not show derived regime claims in this view.
        regimeSummary.Visibility = regimeStatisticsExpander.Visibility = IsRawObservation ? Visibility.Collapsed : Visibility.Visible;
        if (IsRawObservation) { regimeStrip.Visibility = Visibility.Collapsed; return; }
        regimeStrip.Visibility=showStrip?Visibility.Visible:Visibility.Collapsed;
        if(chartResponse.ValueKind!=JsonValueKind.Object)return;
        var segments=chartResponse.GetProperty("valuationSegments").EnumerateArray().ToArray();
        var matches = ChartSegmentSelection.Match(segments, Levels, regimeFilter).ToHashSet();
        regimeSummary.Text=segments.Length==0?"暂无可判定区间":$"{segments.Length} 个历史阶段";
        if (regimeFilter > 0) regimeSummary.Text += $" · 匹配 {matches.Count} 段";
        ToolTipService.SetToolTip(regimeSummary, "点击色带查看阶段统计；筛选只弱化显示，不删除原始数据。缺口不视为合理估值。");
        for (int segmentIndex = 0; segmentIndex < segments.Length; segmentIndex++)
        {
            var segment = segments[segmentIndex];
            if (!dateIndex.TryGetValue(Text(segment,"startDate"), out int a)
                || !dateIndex.TryGetValue(Text(segment,"endDate"), out int b)) continue;
            if(a<0||b<left||a>right)continue;
            var box=new Rectangle {Height=20,Width=Math.Max(2,ChartX(Math.Min(b,right))-ChartX(Math.Max(a,left))),Fill=LevelBrush(Text(segment,"level")),Opacity=matches.Contains(segmentIndex)?.7:.15};
            if (segmentIndex == locatedSegment) { box.Stroke = Primary; box.StrokeThickness = 2; }
            Canvas.SetLeft(box,ChartX(Math.Max(a,left))); regimeStrip.Children.Add(box);
            int current = segmentIndex;
            box.Tapped+=(_,_)=> { locatedSegment = current; FocusSegment(segment); };
            ToolTipService.SetToolTip(box,$"{Text(segment,"startDate")} — {Text(segment,"endDate")} · {Text(segment,"level")}");
        }
    }
    private void RefreshRegimeFilter()
    {
        rebuildingRegimeFilter = true;
        regimeFilterBox.Items.Clear();
        regimeFilterBox.Items.Add("全部估值阶段");
        foreach (var level in Levels) regimeFilterBox.Items.Add("只看" + Text(level, "label"));
        regimeFilterBox.SelectedIndex = Math.Clamp(regimeFilter, 0, regimeFilterBox.Items.Count - 1);
        regimeFilter = regimeFilterBox.SelectedIndex;
        rebuildingRegimeFilter = false;
    }
    private void LocateFilteredRegime(int direction)
    {
        if (chartResponse.ValueKind != JsonValueKind.Object) return;
        var segments = chartResponse.GetProperty("valuationSegments").EnumerateArray().ToArray();
        int next = ChartSegmentSelection.Locate(ChartSegmentSelection.Match(segments, Levels, regimeFilter), locatedSegment, direction);
        if (next < 0) { regimeSummary.Text = "没有符合当前筛选的已验证估值阶段；保留原日期范围"; return; }
        locatedSegment = next; FocusSegment(segments[next]);
    }
    private void FocusSegment(JsonElement segment)
    {
        from.Date=DateTimeOffset.Parse(Text(segment,"startDate"));to.Date=DateTimeOffset.Parse(Text(segment,"endDate"));ZoomToDates();
        regimeSummary.Text=$"{Text(segment,"level")} · {Text(segment,"startDate")} — {Text(segment,"endDate")} · {Format(segment,"tradingDays")}个交易日\n"+
            $"最低分位 {Format(segment,"minPercentile","%")} / 最高 {Format(segment,"maxPercentile","%")} / 平均 {Format(segment,"averagePercentile","%")} · 指数涨跌 {Format(segment,"indexReturn","%")}";
    }
    private void LocateRegime(bool high,int direction)
    {
        if(chartResponse.ValueKind!=JsonValueKind.Object)return;
        var all=chartResponse.GetProperty("valuationSegments").EnumerateArray().ToArray();
        // Names are presentation configuration, not a stable classification key.
        var labels = (high ? Levels.TakeLast(2) : Levels.Take(2)).Select(level => Text(level, "label")).ToHashSet(StringComparer.Ordinal);
        var candidates=Enumerable.Range(0,all.Length).Where(i=>labels.Contains(Text(all[i],"level"))).ToArray();
        int[] matching=direction==0?candidates:direction<0?candidates.Where(i=>locatedSegment<0||i<locatedSegment).ToArray():candidates.Where(i=>i>locatedSegment).ToArray();
        if(matching.Length==0){regimeSummary.Text="没有符合条件的已验证估值区间";return;}
        locatedSegment=direction>0?matching[0]:matching[^1];FocusSegment(all[locatedSegment]);
    }
    /// <summary>Use server-calculated price brackets, independently of CDF ranks.</summary>
    private static string BandPositionText(JsonElement row)
    {
        if (ChartBandRuns.Read(0, row) is null)
            return BandUnavailableText(row);
        if (!row.TryGetProperty("bandPosition", out var position) || position.ValueKind != JsonValueKind.Object)
            return Text(row, "bandMissingReason");
        var result = Text(position, "label");
        if (Number(position, "distanceToLowerPoints") is {} lower)
            result += $" · 距下方线 {lower:N2} 点";
        if (Number(position, "distanceToUpperPoints") is {} upper)
            result += $" · 距上方线 {upper:N2} 点";
        return result;
    }

    private static string BandUnavailableText(JsonElement row)
    {
        var reason = Text(row, "bandMissingReason");
        return string.IsNullOrWhiteSpace(reason) || reason == "—" ? "估值带数据缺失或异常" : reason;
    }

    private bool IsRawObservation => SelectedTag(chartMode) == "raw" && SourceMetric != "composite";
    private string RawObservationReadout(JsonElement row)
        => GuanlanDesktop.Services.ResearchRawReadout.Build(Text(row,"tradeDate"), Number(row,"closePrice"),
            SourceMetric, ((ComboBoxItem)metric.SelectedItem).Content.ToString() ?? "", Number(row,"metricValue"));

    private string ProfessionalTooltip(JsonElement row)
    {
        var facts = ChartTooltipFacts.Read(row, SourceMetric);
        var text=$"{name} · {code}\n{facts.TradeDate} · 收盘 {Format(row,"closePrice")}\n{((ComboBoxItem)metric.SelectedItem).Content}  {Format(row,"metricValue")}\n昂贵百分位 {Format(row,"percentile","%")} · 综合 {Format(row,"compositePercentile","%")}\n{facts.ValuationDetailLevel}\n{((ComboBoxItem)horizon.SelectedItem).Content} · {((ComboBoxItem)perspective.SelectedItem).Content}";
        if (SourceMetric == "close")
            text=$"{name} · {code}\n{facts.TradeDate} · 收盘 {Format(row,"closePrice")} 点\n原始指数点位，不代表估值高低";
        if (IsRawObservation)
            text = $"{name} · {code}\n{RawObservationReadout(row)}\n原始日频数据";
        if (SelectedTag(chartMode) == "comparison")
        {
            text=$"{name} · {code}\n{facts.TradeDate} · 收盘 {Format(row,"closePrice")} 点";
            foreach (var m in OverlayMetrics.Where(m => !hiddenSeries.Contains(m.Key)))
            {
                double? rank=m.Key=="composite"?Number(row,m.Field):Nested(row,"percentiles",m.Key);
                string unit=m.Key is "dividend_yield" or "composite"?"%":"x";
                text+=$"\n{m.Label} {Format(row,m.Field,unit)} · 分位 {(rank is {} p ? p.ToString("N2")+"%" : "缺失")}";
            }
            text+=$"\n{((ComboBoxItem)horizon.SelectedItem).Content} · {((ComboBoxItem)perspective.SelectedItem).Content}";
        }
        if(SelectedTag(chartMode)=="valuation_band")
        {
            foreach(var q in new[]{"q10","q30","q50","q70","q90"})text+=$"\n{q[1..]}%估值线  {ChartBandRuns.Value(row,q)?.ToString("N2") ?? "—"}";
            text += "\n" + BandPositionText(row);
        }
        if(facts.MetricValue is null && facts.MetricRawValue is {} original)
            text+=$"\n原始值 {original:N2}（不参与估值计算）";
        if(!string.IsNullOrWhiteSpace(facts.MissingReason)) text+="\n"+facts.MissingReason;
        if(SelectedTag(chartMode)=="price_state") text+=$"\n着色依据：综合估值 {Format(row,"statePercentile","%")}";
        text+=$"\n更新 {facts.UpdatedAt}";
        if (!IsRawObservation) text += "\n" + Text(row,"calculationReason");
        return text;
    }
    private void ReadSettings()
    {
        viewSettings = SettingsStore.Load();
        // Price-first and PIT-first are safety-critical landing defaults,
        // regardless of the last session's comparison/perspective choices.
        // Current-source history remains available as an explicit in-session
        // selection, but must never silently become the next launch default.
        foreach (var (box, value) in new[] { (metric, "closePrice"), (chartMode, "raw"),
            (horizon, viewSettings.Period), (perspective, "pit") })
            foreach (ComboBoxItem item in box.Items) if ((string)item.Tag == value) { box.SelectedItem = item; break; }
        fillAreas = viewSettings.FillAreas; showStrip = viewSettings.ShowStrip;
        showGaps = viewSettings.ShowGaps;
        showExtrema = viewSettings.ShowExtrema;
        regimeFilter = 0;
        logScale = viewSettings.LogScale; naturalAxis = viewSettings.NaturalAxis; lightTheme = viewSettings.LightTheme;
        hiddenSeries.UnionWith(viewSettings.HiddenSeries);
        hiddenSeries.Remove("closePrice");
    }
    private void SaveSettings()
    {
        if (!ready) return;
        viewSettings.Metric = SelectedTag(metric); viewSettings.Mode = SelectedTag(chartMode);
        viewSettings.Period = SelectedTag(horizon); viewSettings.Perspective = SelectedTag(perspective);
        viewSettings.FillAreas = fillAreas; viewSettings.ShowStrip = showStrip;
        viewSettings.ShowGaps = showGaps;
        viewSettings.ShowExtrema = showExtrema;
        viewSettings.RegimeFilter = regimeFilter;
        viewSettings.LogScale = logScale; viewSettings.NaturalAxis = naturalAxis; viewSettings.LightTheme = lightTheme;
        viewSettings.HiddenSeries = new(hiddenSeries);
        if (!string.IsNullOrWhiteSpace(code)) viewSettings.QueryRanges[code] = new(queryStart, queryEnd);
        if (rows.Length > 0 && left >= 0 && right >= left && right < rows.Length)
            // Record edge intent before refresh clears rows. A historical viewport
            // stays fixed; an open-ended viewport touching the latest row grows.
            viewSettings.Ranges[code] = new(Text(rows[left], "tradeDate"), Text(rows[right], "tradeDate"),
                FollowLatest: queryEnd is null && right == rows.Length - 1, FollowStart: left == 0);
        SettingsStore.Submit(viewSettings);
        if (SettingsStore.LastWriteFailed) status.Text = "图表设置暂未保存，请检查本机设置目录的写入权限。";
    }
    private string ExportPath(string extension)
    {
        const string directory=@"E:\观澜指数估值软件\导出";Directory.CreateDirectory(directory);
        return System.IO.Path.Combine(directory,$"历史估值-{DateTime.Now:yyyyMMdd-HHmmss}-{Guid.NewGuid():N}.{extension}");
    }
    private void ExportData()
    {
        if(rows.Length==0||right<left)return;
        string? path = null;
        try {
            var selected = rows.Skip(left).Take(right-left+1).ToArray();
            var metadata = DailyChartExport.Metadata(chartResponse, selected);
            path=ExportPath("csv");
            using (var writer=new StreamWriter(new FileStream(ChartExportCommit.DataStage(path),FileMode.CreateNew),new UTF8Encoding(true)))
                DailyChartExport.WriteCsv(writer, chartResponse, selected);
            using (var writer=new StreamWriter(new FileStream(ChartExportCommit.MetadataStage(path),FileMode.CreateNew),new UTF8Encoding(false)))
                writer.Write(metadata);
            ChartExportCommit.Commit(path);
            status.Text=$"已导出 {selected.Length:N0} 条原始日频记录及计算说明：{path}";
        }catch(Exception e)when(e is IOException or UnauthorizedAccessException or JsonException)
        { ChartExportCommit.Cleanup(path); status.Text="导出失败，未创建不完整数据文件"; }
    }
    private async void ExportImage()
    {
        if (exportingImage || drawing) return;
        if (rows.Length == 0 || right < left || plot.ActualWidth < 120)
        { status.Text = "请先加载日频数据，再导出图表"; return; }
        exportingImage = true;
        string? path = null;
        try
        {
            // Commit coalesced wheel/drag changes before capturing both metadata
            // and pixels. Otherwise the new dates can describe the previous frame.
            Draw();
            var selected = rows.Skip(left).Take(right - left + 1).ToArray();
            var metadata = JsonSerializer.Deserialize<Dictionary<string, object?>>(DailyChartExport.Metadata(chartResponse, selected))!;
            // A query or display change during either async render step invalidates
            // the attempt. Old dates/configuration must never describe a new image.
            string Fingerprint() => JsonSerializer.Serialize(new { requestVersion, renderRevision, left, right,
                pendingDraw = redrawTimer?.IsRunning == true,
                mode = SelectedTag(chartMode), metric = SelectedTag(metric), period = SelectedTag(horizon),
                perspective = SelectedTag(perspective), lightTheme, naturalAxis, logScale, fillAreas, showGaps, showExtrema,
                hidden = hiddenSeries.OrderBy(x => x).ToArray(), width = plot.ActualWidth });
            string fingerprint = Fingerprint();
            imageTitle.Text = $"{name} · {Text(chartResponse, "indexCode")}   {((ComboBoxItem)metric.SelectedItem).Content} / {((ComboBoxItem)chartMode.SelectedItem).Content}";
            int available = selected.Count(row => ModeValue(row) is not null);
            imageCaption.Text = $"{Text(selected[0], "tradeDate")} — {Text(selected[^1], "tradeDate")} · {selected.Length:N0} 个交易日\n" +
                $"主序列非空值 {available:N0} / {selected.Length:N0} · 行情日期覆盖不代表估值字段完整\n" +
                $"{((ComboBoxItem)horizon.SelectedItem).Content} · {((ComboBoxItem)perspective.SelectedItem).Content} · {(naturalAxis ? "自然日轴" : "交易日轴")} · {(logScale && !PercentAxis ? "对数坐标" : "线性坐标")}\n" +
                "观澜指数估值终端 · 本机研究数据；缺失值不补零，来源与计算配置见同名说明文件。";
            imageTitle.Foreground = imageCaption.Foreground = Hex(lightTheme ? "#1E2632" : "#F1F3F5");
            imageSurface.Background = Hex(lightTheme ? "#F7F9FC" : "#151A22");
            imageTitle.Visibility = imageCaption.Visibility = Visibility.Visible;
            imageSurface.UpdateLayout();
            HidePointer();
            var bitmap = new RenderTargetBitmap();
            await bitmap.RenderAsync(imageSurface);
            var pixels = await bitmap.GetPixelsAsync();
            if (!IsLoaded || fingerprint != Fingerprint() || bitmap.PixelWidth == 0 || bitmap.PixelHeight == 0)
            { status.Text = "图表在导出时发生变化，请重新导出；未创建文件"; return; }
            metadata["format"] = "PNG";
            metadata["sampling"] = "raster image of the current chart; use CSV for original daily rows";
            metadata.Remove("missingValueEncoding"); metadata.Remove("textSafety");
            metadata["display"] = JsonSerializer.Deserialize<JsonElement>(fingerprint);
            metadata["title"] = imageTitle.Text; metadata["caption"] = imageCaption.Text;
            metadata["pixelWidth"] = bitmap.PixelWidth; metadata["pixelHeight"] = bitmap.PixelHeight;
            metadata["primarySeriesNonNullCount"] = available;
            path = ExportPath("png");
            string imageStage = ChartExportCommit.DataStage(path);
            using (var file = new FileStream(imageStage, FileMode.CreateNew))
            using (var stream = file.AsRandomAccessStream())
            {
                var encoder = await BitmapEncoder.CreateAsync(BitmapEncoder.PngEncoderId, stream);
                encoder.SetPixelData(BitmapPixelFormat.Bgra8, BitmapAlphaMode.Premultiplied,
                    (uint)bitmap.PixelWidth, (uint)bitmap.PixelHeight, 96, 96, pixels.ToArray());
                await encoder.FlushAsync();
            }
            using (var file = File.OpenRead(imageStage))
                metadata["imageSha256"] = Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(file));
            using (var writer = new StreamWriter(new FileStream(ChartExportCommit.MetadataStage(path), FileMode.CreateNew), new UTF8Encoding(false)))
                writer.Write(JsonSerializer.Serialize(metadata, new JsonSerializerOptions { WriteIndented = true }));
            ChartExportCommit.Commit(path);
            status.Text = $"已导出图表及计算说明：{path}";
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException or JsonException or System.Runtime.InteropServices.COMException)
        { ChartExportCommit.Cleanup(path); status.Text = "图表导出失败，未创建不完整文件"; }
        finally
        {
            imageTitle.Visibility = imageCaption.Visibility = Visibility.Collapsed;
            exportingImage = false;
        }
    }
}
