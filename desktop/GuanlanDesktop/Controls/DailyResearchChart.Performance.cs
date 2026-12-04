using System.Text.Json;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;

namespace GuanlanDesktop.Controls;

public sealed partial class DailyResearchChart
{
    private readonly StackPanel latestPerformancePanel = new() { Spacing = 18,
        Margin = new Thickness(0, 12, 0, 4) };

    private void AddLatestPerformance(JsonElement response)
    {
        latestPerformancePanel.Children.Clear();
        var day = Text(response.GetProperty("latestObservation"), "tradeDate");
        var items = GuanlanDesktop.Services.LatestPerformanceSnapshot.Read(response, day);
        if (items.Count == 0) return;
        var panel = latestPerformancePanel;
        panel.Children.Add(new TextBlock { Text = "阶段表现", FontSize = 22, Foreground = Primary,
            FontWeight = Microsoft.UI.Text.FontWeights.SemiBold });
        var grid = new Grid { ColumnSpacing = 22, RowSpacing = 14 };
        grid.SizeChanged += (_, _) => LayoutMetricStrip(grid);
        foreach (var entry in items)
        {
            var card = new StackPanel { Spacing = 6 };
            card.Children.Add(new TextBlock { Text = entry.Label, FontSize = 14, Foreground = Secondary });
            card.Children.Add(new TextBlock { Text = $"{entry.ReturnPercent:+0.00;-0.00;0.00}%", FontSize = 28,
                FontWeight = Microsoft.UI.Text.FontWeights.SemiBold, Foreground = Primary });
            ToolTipService.SetToolTip(card, entry.Key == "previousTradingDay"
                ? $"前收 {entry.ComparisonClose:N2}点"
                : $"基准 {entry.ComparisonDate} · {entry.ComparisonClose:N2}点");
            AutomationProperties.SetName(card, $"{entry.Label}收益 {entry.ReturnPercent:+0.00;-0.00;0.00}%，基准日期 {entry.ComparisonDate}，基准点位 {entry.ComparisonClose:N2}");
            AutomationProperties.SetAutomationId(card, "LatestPerformance_" + entry.Key);
            grid.Children.Add(new Border { Child = card, Padding = new Thickness(0, 6, 0, 14),
                BorderThickness = new Thickness(0, 0, 0, 1), BorderBrush = Hex("#293545") });
        }
        LayoutMetricStrip(grid);
        panel.Children.Add(grid);
        if (GuanlanDesktop.Services.LatestPerformanceSnapshot.ReadYearRange(response, day) is { } range)
        {
            var rangePanel = new StackPanel { Spacing = 10, Margin = new Thickness(0, 2, 0, 0) };
            rangePanel.Children.Add(new TextBlock { Text = "近1年点位区间", FontSize = 14, Foreground = Secondary });
            rangePanel.Children.Add(new ProgressBar { Minimum = 0, Maximum = 100,
                Value = range.PositionPercent ?? 0, Height = 4, Foreground = Accent, Background = Hex("#293545"),
                Visibility = range.PositionPercent is null ? Visibility.Collapsed : Visibility.Visible });
            var ends = new Grid { ColumnSpacing = 20 };
            ends.ColumnDefinitions.Add(new ColumnDefinition());
            ends.ColumnDefinitions.Add(new ColumnDefinition());
            var low = new StackPanel { Spacing = 4 };
            low.Children.Add(new TextBlock { Text = $"最低 {range.LowClose:N2}", FontSize = 17, Foreground = Primary });
            low.Children.Add(new TextBlock { Text = range.LowDate, FontSize = 13, Foreground = Secondary });
            ends.Children.Add(low);
            var high = new StackPanel { Spacing = 4, HorizontalAlignment = HorizontalAlignment.Right };
            high.Children.Add(new TextBlock { Text = $"最高 {range.HighClose:N2}", FontSize = 17, Foreground = Primary });
            high.Children.Add(new TextBlock { Text = range.HighDate, FontSize = 13, Foreground = Secondary,
                HorizontalAlignment = HorizontalAlignment.Right });
            Grid.SetColumn(high, 1); ends.Children.Add(high); rangePanel.Children.Add(ends);
            var rangeSummary = range.PositionPercent is null
                ? $"区间仅有单一点位 · {range.LowClose:N2}点"
                : $"当前区间位置 {range.PositionPercent:N2}% · 较低点 +{range.RiseFromLowPercent:N2}% · 距高点 {range.DrawdownFromHighPercent:N2}%";
            rangePanel.Children.Add(new TextBlock { Text = rangeSummary, FontSize = 13,
                Foreground = Secondary, TextWrapping = TextWrapping.Wrap });
            AutomationProperties.SetName(rangePanel, rangeSummary + $"，最低 {range.LowClose:N2}点 {range.LowDate}，最高 {range.HighClose:N2}点 {range.HighDate}");
            AutomationProperties.SetAutomationId(rangePanel, "LatestOneYearRange");
            panel.Children.Add(rangePanel);
        }
        AutomationProperties.SetAutomationId(panel, "LatestIndexPerformance");
    }
}
