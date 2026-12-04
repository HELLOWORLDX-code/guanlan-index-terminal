using System.Text.Json;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;

namespace GuanlanDesktop.Controls;

public sealed partial class DailyResearchChart
{
    private readonly StackPanel statisticsBody = new() { Spacing = 16, HorizontalAlignment = HorizontalAlignment.Stretch };

    /// <summary>Same daily server statistics, presented as divided rows and proportional bars.</summary>
    private void UpdateStatisticsPanel(JsonElement response)
    {
        statisticsBody.Children.Clear();
        var data = ChartRegimeStatistics.Read(response);
        TextBlock Label(string text, double size = 14, bool muted = false) => new()
        { Text = text, FontSize = size, Foreground = muted ? Secondary : Primary, TextWrapping = TextWrapping.Wrap };
        if (!data.Available) { statisticsBody.Children.Add(Label("阶段统计尚未返回")); return; }
        statisticsBody.Children.Add(Label($"{data.Start} — {data.End} · 完整查询区间", 13, true));
        var distribution = new Grid { ColumnSpacing = 16, RowSpacing = 16 };
        distribution.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(80) });
        distribution.ColumnDefinitions.Add(new ColumnDefinition());
        distribution.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(85) });
        distribution.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(72) });
        void Cell(FrameworkElement element, int row, int col)
        { Grid.SetRow(element, row); Grid.SetColumn(element, col); distribution.Children.Add(element); }
        distribution.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        foreach (var (title, col) in new[] { ("估值状态", 0), ("占全部行情日期", 1), ("日数", 2), ("比例", 3) })
            Cell(Label(title, 12, true), 0, col);
        for (int i = 0; i < data.Levels.Count; i++)
        {
            var item = data.Levels[i]; int row = i + 1;
            distribution.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            Cell(Label(item.Label), row, 0);
            if (item.Share is {} share)
            {
                var bar = new ProgressBar { Minimum = 0, Maximum = 100, Value = share,
                    Height = 6, VerticalAlignment = VerticalAlignment.Center, Foreground = LevelBrush(item.Label) };
                AutomationProperties.SetName(bar, $"{item.Label} 占比 {share:F2}%");
                Cell(bar, row, 1);
            }
            else Cell(Label("无可用比例", 12, true), row, 1);
            var days = Label(item.Days is {} n ? $"{n:N0} 天" : "—");
            days.HorizontalAlignment = HorizontalAlignment.Right; Cell(days, row, 2);
            var percent = Label(item.Share is {} p ? $"{p:F2}%" : "—");
            percent.HorizontalAlignment = HorizontalAlignment.Right; Cell(percent, row, 3);
        }
        statisticsBody.Children.Add(distribution);
        statisticsBody.Children.Add(new Border { Height = 1, Background = Hex(lightTheme ? "#DDE2E9" : "#303846") });
        var dates = new Grid { ColumnSpacing = 24, RowSpacing = 14 };
        var entries = new[]
        {
            ("最近低估起点", data.LastLow), ("最近高估起点", data.LastHigh),
            ("区间末日状态持续", data.Duration is {} duration ? $"{duration:N0} 个行情日" : "不可判定"),
            ("缺少可判定估值", data.MissingDays is {} missing ? $"{missing:N0} 天" : "—")
        };
        foreach (var (title, value) in entries)
        {
            var section = new StackPanel { Spacing = 6 };
            section.Children.Add(Label(title, 12, true)); section.Children.Add(Label(value, 18));
            dates.Children.Add(section);
        }
        void Layout()
        {
            int columns = dates.ActualWidth >= 760 ? 4 : dates.ActualWidth >= 400 ? 2 : 1;
            if (dates.ColumnDefinitions.Count == columns) return;
            dates.ColumnDefinitions.Clear(); dates.RowDefinitions.Clear();
            for (int i = 0; i < columns; i++) dates.ColumnDefinitions.Add(new ColumnDefinition());
            for (int i = 0; i < (entries.Length + columns - 1) / columns; i++)
                dates.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            for (int i = 0; i < dates.Children.Count; i++)
            { var cell = (FrameworkElement)dates.Children[i]; Grid.SetRow(cell, i / columns); Grid.SetColumn(cell, i % columns); }
        }
        dates.SizeChanged += (_, _) => Layout(); Layout();
        statisticsBody.Children.Add(dates);
        var explanation = new Expander { Header = "统计口径", HorizontalAlignment = HorizontalAlignment.Stretch,
            Content = Label("统计覆盖完整查询区间，不随局部缩放改变。缺失估值不归入五档，比例不剔除缺失日期。日期覆盖不等于交易日历完整。", 13, true) };
        statisticsBody.Children.Add(explanation);
        AutomationProperties.SetName(statisticsBody, ChartRegimeStatistics.Describe(response));
    }
}
