using System.Text.Json;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;

namespace GuanlanDesktop.Controls;

public sealed partial class DailyResearchChart
{
    private readonly StackPanel latestMetricsPanel = new() { Spacing = 8 };
    private readonly StackPanel latestMetricsDetails = new() { Spacing = 10 };
    private readonly TextBlock latestValuationReadout = new() { FontSize = 15, Foreground = Secondary, TextWrapping = TextWrapping.Wrap };
    private string quoteHeaderCode = "", quoteHeaderDate = "";

    // The page supplies only an already-verified quote identity/date. This is a
    // duplicate-presentation hint, never a source of chart or valuation values.
    public void SetQuoteHeader(string canonicalId, string? tradeDate)
    {
        quoteHeaderCode = canonicalId;
        quoteHeaderDate = DateOnly.TryParseExact(tradeDate, "yyyy-MM-dd", System.Globalization.CultureInfo.InvariantCulture,
            System.Globalization.DateTimeStyles.None, out var day) && day <= DateOnly.FromDateTime(DateTime.Today)
            ? tradeDate! : "";
    }

    private void UpdateLatestMetrics(JsonElement response)
    {
        latestMetricsPanel.Children.Clear();
        latestMetricsDetails.Children.Clear();
        latestPerformancePanel.Children.Clear();
        bool hasObservation = response.TryGetProperty("latestObservation", out var observed)
            && observed.ValueKind == JsonValueKind.Object;
        string day = hasObservation ? Text(observed, "tradeDate") : "";
        bool validObservation = hasObservation && DateOnly.TryParseExact(day, "yyyy-MM-dd", System.Globalization.CultureInfo.InvariantCulture,
            System.Globalization.DateTimeStyles.None, out var date) && date <= DateOnly.FromDateTime(DateTime.Today);
        StackPanel? quote = null;
        var values = new Grid { ColumnSpacing = 16, RowSpacing = 8,
            HorizontalAlignment = HorizontalAlignment.Stretch };
        values.SizeChanged += (_, _) => LayoutMetricStrip(values);
        bool hasRanks = false;
        var displayed = new HashSet<string>();
        foreach (var (field, key, label, unit) in new[] {
            ("closePrice", "close", "最新收盘", "点"),
            ("peSource", "pe_source", "PE", "x"),
            ("peTtm", "pe_ttm", "PE-TTM", "x"), ("peLyr", "pe_lyr", "PE 静态", "x"),
            ("pb", "pb", "PB", "x"), ("earningsYield", "earnings_yield", "盈利收益率", "%"),
            ("psTtm", "ps_ttm", "PS-TTM", "x"), ("dividendYield", "dividend_yield", "股息率", "%") })
        {
            if (!validObservation) break;
            var published = GuanlanDesktop.Services.RecentMetricPresentation.Read(response, field, key,
                DateOnly.FromDateTime(DateTime.Today));
            if (published is null) continue;
            double value = published.Value;
            bool isDerived = key == "earnings_yield";
            if (isDerived && !GuanlanDesktop.Services.DerivedEarningsYield.IsValid(observed)) continue;
            displayed.Add(field);
            if (key == "close")
            {
                if (quoteHeaderCode == code && quoteHeaderDate == published.Date) continue;
                quote = new StackPanel { Spacing = 6, VerticalAlignment = VerticalAlignment.Top };
                quote.Children.Add(new TextBlock { Text = "收盘点位", FontSize = 14, Foreground = Secondary });
                quote.Children.Add(new TextBlock { Text = value.ToString("N2", System.Globalization.CultureInfo.InvariantCulture),
                    FontSize = 40, Foreground = Primary, FontWeight = Microsoft.UI.Text.FontWeights.SemiBold });
                var daily = GuanlanDesktop.Services.LatestPerformanceSnapshot.Read(response, day)
                    .FirstOrDefault(item => item.Key == "previousTradingDay");
                if (daily is not null)
                {
                    var change = new TextBlock { Text = $"{daily.ReturnPercent:+0.00;-0.00;0.00}%", FontSize = 18,
                        Foreground = Primary, FontWeight = Microsoft.UI.Text.FontWeights.SemiBold };
                    AutomationProperties.SetAutomationId(change, "LatestQuoteChange");
                    AutomationProperties.SetName(change, $"当日涨跌幅 {daily.ReturnPercent:+0.00;-0.00;0.00}%");
                    ToolTipService.SetToolTip(change, $"前收 {daily.ComparisonClose:N2} 点 · {daily.ComparisonDate}");
                    quote.Children.Add(change);
                }
                quote.Children.Add(new TextBlock { Text = published.Date, FontSize = 13, Foreground = Secondary });
                AutomationProperties.SetAutomationId(quote, "LatestMetric_closePrice");
                AutomationProperties.SetName(quote, $"收盘点位 {value:N2} 点，数据日期 {published.Date}");
                continue;
            }
            var item = new StackPanel { Spacing = 4 };
            item.Children.Add(new TextBlock { Text = label, MinHeight = 20,
                FontSize = 14, Foreground = Secondary });
            item.Children.Add(new TextBlock { Text = value.ToString("N2", System.Globalization.CultureInfo.InvariantCulture) + unit,
                FontSize = 26, MinHeight = 34, Foreground = Primary,
                FontWeight = Microsoft.UI.Text.FontWeights.SemiBold, TextWrapping = TextWrapping.Wrap });
            item.Children.Add(new TextBlock { Text = published.Date, FontSize = 13, Foreground = Secondary });
            var rank = isDerived ? null : published.Rank;
            if (isDerived)
            {
                item.Children.Add(new TextBlock { Text = "PE-TTM倒数", FontSize = 14, Foreground = Secondary });
                ToolTipService.SetToolTip(item, "盈利收益率 = 100 ÷ PE-TTM；不是股息率，不重复计入综合估值。");
            }
            if (rank is not null)
            {
                hasRanks = true;
                item.Children.Add(new ProgressBar { Minimum = 0, Maximum = 100, Value = rank.Percentile,
                    Height = 3, Foreground = Accent, Background = Hex("#293545") });
                var rankText = new TextBlock { Text = $"分位 {rank.Percentile:N2}% · {rank.State}", FontSize = 13,
                    Foreground = Secondary, TextWrapping = TextWrapping.Wrap };
                AutomationProperties.SetAutomationId(rankText, "LatestRank_" + field);
                item.Children.Add(rankText);
            }
            AutomationProperties.SetAutomationId(item, "LatestMetric_" + field);
            AutomationProperties.SetName(item, $"{label} {value:N2}{unit}，数据日期 {published.Date}");
            if (key == "pe_source") ToolTipService.SetToolTip(item, "PE · 保留数据提供方的计算口径");
            values.Children.Add(new Border { Child = item, Padding = new Thickness(0, 4, 12, 4),
                BorderThickness = new Thickness(0, 0, 1, 0), BorderBrush = Hex("#293545") });
        }
        var completeness = GuanlanDesktop.Services.LatestDataCompleteness.Read(response);
        var completenessText = new TextBlock { Text = completeness, FontSize = 14, Foreground = Secondary,
            TextWrapping = TextWrapping.Wrap };
        AutomationProperties.SetAutomationId(completenessText, "LatestDataCompleteness");
        AutomationProperties.SetName(completenessText, completeness);
        ToolTipService.SetToolTip(values, completeness);
        if (validObservation && GuanlanDesktop.Services.LatestPublicationNotice.Read(response, day) is { } publicationNotice)
        {
            var notice = new TextBlock
            {
                Text = publicationNotice,
                FontSize = 14,
                Foreground = Secondary,
                TextWrapping = TextWrapping.Wrap
            };
            AutomationProperties.SetAutomationId(notice, "LatestPublicationNotice");
            AutomationProperties.SetName(notice, publicationNotice);
            latestMetricsPanel.Children.Add(notice);
        }
        // Monthly evidence has its own group, never the daily metric grid.
        var monthlyValues = new Grid { ColumnSpacing = 16, RowSpacing = 8 };
        monthlyValues.SizeChanged += (_, _) => LayoutMetricStrip(monthlyValues);
        foreach (var (field, profileField, label) in new[] { ("peTtm", "peTtm", "PE-TTM"),
            ("pb", "pb", "PB"), ("dividendYield", "dividendYieldPercent", "股息率") })
        {
            if (displayed.Contains(field)
                || GuanlanDesktop.Services.OfficialFactsheet.LoadMonthlyMetric(code, profileField) is not { } monthly) continue;
            var snapshot = new Grid { ColumnSpacing = 16, RowSpacing = 4 };
            for (int i = 0; i < 3; i++)
            {
                snapshot.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
                snapshot.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            }
            snapshot.Children.Add(new TextBlock { Text = label, MinHeight = 20, FontSize = 14, Foreground = Secondary,
                VerticalAlignment = VerticalAlignment.Center });
            snapshot.Children.Add(new TextBlock { Text = monthly.Value.ToString("N2", System.Globalization.CultureInfo.InvariantCulture) + monthly.Unit,
                FontSize = 26, MinHeight = 34, FontWeight = Microsoft.UI.Text.FontWeights.SemiBold, Foreground = Primary,
                TextWrapping = TextWrapping.Wrap, VerticalAlignment = VerticalAlignment.Center });
            snapshot.Children.Add(new TextBlock { Text = $"{monthly.AsOf} · 月末", FontSize = 13, Foreground = Secondary,
                TextWrapping = TextWrapping.Wrap, VerticalAlignment = VerticalAlignment.Center });
            void ArrangeMonthly()
            {
                bool inline = snapshot.ActualWidth >= 420;
                snapshot.ColumnDefinitions[0].Width = inline ? GridLength.Auto : new GridLength(1, GridUnitType.Star);
                snapshot.ColumnDefinitions[1].Width = inline ? GridLength.Auto : new GridLength(0);
                snapshot.ColumnDefinitions[2].Width = inline ? new GridLength(1, GridUnitType.Star) : new GridLength(0);
                for (int i = 0; i < snapshot.Children.Count; i++)
                {
                    Grid.SetColumn((FrameworkElement)snapshot.Children[i], inline ? i : 0);
                    Grid.SetRow((FrameworkElement)snapshot.Children[i], inline ? 0 : i);
                }
            }
            snapshot.SizeChanged += (_, _) => ArrangeMonthly();
            ArrangeMonthly();
            AutomationProperties.SetAutomationId(snapshot, field == "dividendYield" ? "FactsheetDividendSnapshot" : "FactsheetMetric_" + field);
            AutomationProperties.SetName(snapshot, $"月末{label} {monthly.Value:N2}{monthly.Unit}，数据日期 {monthly.AsOf}，非日频数据");
            ToolTipService.SetToolTip(snapshot, "月末资料，不计入每日估值曲线或综合分位。");
            monthlyValues.Children.Add(new Border { Child = snapshot, Padding = new Thickness(0, 4, 0, 4) });
            LayoutMetricStrip(monthlyValues);
        }
        if (values.Children.Count == 0 && quote is null && monthlyValues.Children.Count == 0) return;
        LayoutMetricStrip(values);
        AutomationProperties.SetAutomationId(latestMetricsPanel, "LatestIndexMetrics");
        var updateStamp = validObservation
            ? GuanlanDesktop.Services.LatestObservationTimestamp.Read(observed, DateTimeOffset.Now) : null;
        // A single shared surface separates values from the chart. Monthly
        // evidence stays an independently labelled group with its own date.
        var summaryLayout = new Grid { ColumnSpacing = 20, RowSpacing = 12 };
        summaryLayout.ColumnDefinitions.Add(new ColumnDefinition());
        summaryLayout.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(0) });
        summaryLayout.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        summaryLayout.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        StackPanel? monthlyGroup = null;
        if (quote is not null || values.Children.Count > 0)
        {
            var main = new Grid { ColumnSpacing = 20, RowSpacing = 12 };
            main.ColumnDefinitions.Add(new ColumnDefinition());
            main.ColumnDefinitions.Add(new ColumnDefinition());
            main.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            main.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            if (quote is not null) main.Children.Add(quote);
            if (values.Children.Count > 0) main.Children.Add(values);
            void Reflow()
            {
                bool beside = quote is not null && values.Children.Count > 0 && main.ActualWidth >= 900;
                main.ColumnDefinitions[0].Width = beside ? new GridLength(230) : new GridLength(1, GridUnitType.Star);
                main.ColumnDefinitions[1].Width = beside ? new GridLength(1, GridUnitType.Star) : new GridLength(0);
                Grid.SetColumn(values, beside ? 1 : 0);
                Grid.SetRow(values, beside || quote is null ? 0 : 1);
                LayoutMetricStrip(values);
            }
            main.SizeChanged += (_, _) => Reflow();
            Reflow();
            summaryLayout.Children.Add(main);
        }
        if (monthlyValues.Children.Count > 0)
        {
            monthlyGroup = new StackPanel { Spacing = 4 };
            monthlyGroup.Children.Add(new TextBlock { Text = "月末数据", FontSize = 13, Foreground = Secondary });
            monthlyGroup.Children.Add(monthlyValues);
            AutomationProperties.SetName(monthlyGroup, "独立月末指标，不是每日更新数据");
            summaryLayout.Children.Add(monthlyGroup);
        }
        void ArrangeSummary()
        {
            bool beside = MetricStripLayout.SupplementBeside(summaryLayout.ActualWidth,
                values.Children.Count, monthlyValues.Children.Count) && quote is null;
            summaryLayout.ColumnDefinitions[1].Width = beside ? new GridLength(210) : new GridLength(0);
            if (monthlyGroup is not null)
            {
                Grid.SetColumn(monthlyGroup, beside ? 1 : 0);
                Grid.SetRow(monthlyGroup, beside || (values.Children.Count == 0 && quote is null) ? 0 : 1);
            }
        }
        summaryLayout.SizeChanged += (_, _) => ArrangeSummary();
        ArrangeSummary();
        latestMetricsPanel.Children.Add(new Border { Child = summaryLayout,
            Padding = new Thickness(16, 12, 16, 12), Background = Hex("#151A22"),
            BorderBrush = Hex("#252C38"), BorderThickness = new Thickness(1), CornerRadius = new CornerRadius(4) });
        if (updateStamp is not null)
            latestMetricsDetails.Children.Add(new TextBlock { Text = $"更新 {updateStamp}", FontSize = 13, Foreground = Secondary });
        if (validObservation) AddLatestPerformance(response);
        if (hasRanks) ToolTipService.SetToolTip(latestValuationReadout, "分位：全部有效历史 · 当前视角\n" + completeness);
        if (hasRanks) latestMetricsDetails.Children.Add(latestValuationReadout);
        latestMetricsDetails.Children.Add(completenessText);
        latestMetricsDetails.Children.Add(new TextBlock { Text = "分位：全部有效历史 · 当前视角", FontSize = 13,
            Foreground = Secondary, Visibility = hasRanks ? Visibility.Visible : Visibility.Collapsed });
        AutomationProperties.SetAutomationId(latestValuationReadout, "LatestValuationReadout");
    }

    private static void LayoutMetricStrip(Grid grid)
    {
        int columns = MetricStripLayout.CompactColumns(grid.ActualWidth, grid.Children.Count);
        if (columns == 0) return;
        int rows = (grid.Children.Count + columns - 1) / columns;
        if (grid.ColumnDefinitions.Count != columns || grid.RowDefinitions.Count != rows)
        {
            grid.ColumnDefinitions.Clear();
            grid.RowDefinitions.Clear();
            for (int i = 0; i < columns; i++)
                grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            for (int i = 0; i < rows; i++)
                grid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        }
        for (int i = 0; i < grid.Children.Count; i++)
        {
            Grid.SetRow((FrameworkElement)grid.Children[i], i / columns);
            Grid.SetColumn((FrameworkElement)grid.Children[i], i % columns);
            if (grid.Children[i] is Border cell && cell.BorderBrush is not null)
                cell.BorderThickness = new Thickness(0, 0, (i + 1) % columns == 0 || i == grid.Children.Count - 1 ? 0 : 1, 0);
        }
    }
}
