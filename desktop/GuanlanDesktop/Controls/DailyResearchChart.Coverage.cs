using System.Text.Json;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;
namespace GuanlanDesktop.Controls;

public sealed partial class DailyResearchChart
{
    private readonly StackPanel metricCoverageBody = new() { Spacing = 12, HorizontalAlignment = HorizontalAlignment.Stretch };

    private void UpdateMetricCoverage(JsonElement response)
    {
        metricCoverageBody.Children.Clear();
        TextBlock Label(string text, bool muted = false) => new() { Text = text, FontSize = 14,
            Foreground = muted ? Secondary : Primary, TextWrapping = TextWrapping.Wrap };
        metricCoverageBody.Children.Add(Label("日频指标覆盖 · 当前查询区间"));
        IReadOnlyList<MetricCoverageRow> entries;
        try { entries = ChartMetricCoverage.Read(response); }
        catch (InvalidDataException) { metricCoverageBody.Children.Add(Label("覆盖统计校验未通过", true)); return; }
        if (entries.Count == 0) { metricCoverageBody.Children.Add(Label("尚无覆盖统计", true)); return; }
        foreach (var item in entries)
        {
            var section = new StackPanel { Spacing = 6 };
            var heading = new Grid { ColumnSpacing = 20 };
            heading.ColumnDefinitions.Add(new ColumnDefinition());
            heading.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            heading.Children.Add(Label(item.Label));
            var count = Label($"{item.Available:N0} / {item.Observed:N0} 天");
            Grid.SetColumn(count, 1); heading.Children.Add(count); section.Children.Add(heading);
            if (item.Percent is {} percent)
            {
                var bar = new ProgressBar { Minimum = 0, Maximum = 100, Value = percent, Height = 5, Foreground = Accent };
                AutomationProperties.SetName(bar, $"{item.Label} 原始指标覆盖 {percent:F2}%");
                section.Children.Add(bar);
            }
            section.Children.Add(Label(item.Available > 0 ? $"{item.First} — {item.Last}"
                : item.Observed > 0 ? "本区间暂无可用日频指标" : "本区间暂无行情记录", true));
            metricCoverageBody.Children.Add(section);
            metricCoverageBody.Children.Add(new Border { Height = 1, Background = Hex(lightTheme ? "#DDE2E9" : "#303846") });
        }
        metricCoverageBody.Children.Add(Label("比例按已有行情日期计算；指标覆盖不等于当时可得性或完整估值模型通过验证。", true));
        AutomationProperties.SetAutomationId(metricCoverageBody, "DailyMetricCoverage");
    }
}
