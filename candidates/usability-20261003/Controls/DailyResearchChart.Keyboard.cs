using System.Text.Json;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Input;
using Windows.System;

namespace GuanlanDesktop.Controls;

public sealed partial class DailyResearchChart
{
    private readonly TextBlock dailyPointLabel = new() { Text = "逐日详情 · 选择交易日", TextWrapping = TextWrapping.Wrap };
    private readonly Button dailyPointButton = new() { IsEnabled = false, IsTabStop = true,
        UseSystemFocusVisuals = true, HorizontalAlignment = HorizontalAlignment.Left };
    private readonly Expander dailyPointExpander = new() { Header = "交易日详情",
        HorizontalAlignment = HorizontalAlignment.Stretch, IsEnabled = false };

    private void InitializeDailyNavigation(StackPanel root)
    {
        dailyPointButton.Content = dailyPointLabel;
        const string help = "回车或空格查看选中交易日；左右键逐个交易日移动；Home、End跳到已加载查询首末；F6打开可滚动悬浮详情；Escape清除选点。";
        AutomationProperties.SetAutomationId(dailyPointButton, "HistoryChartDailyPoint");
        AutomationProperties.SetName(dailyPointButton, "逐日详情，选择交易日");
        AutomationProperties.SetHelpText(dailyPointButton, help);
        ToolTipService.SetToolTip(dailyPointButton, help);
        dailyPointButton.Click += (_, _) => NavigateDailyPoint("select");
        // Only this focusable button owns day keys. Other selectors, range
        // thumbs, the page, and Tab retain their native keyboard semantics.
        dailyPointButton.KeyDown += DailyPointKeyDown;
        AutomationProperties.SetAutomationId(dailyPointExpander, "HistoryChartDailyDetails");
        dailyPointExpander.Content = new ScrollViewer { Content = selectedPointDetails,
            MaxHeight = 520, VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
            HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled };
        var panel = new StackPanel { Spacing = 8 };
        panel.Children.Add(dailyPointButton);
        panel.Children.Add(dailyPointExpander);
        root.Children.Insert(root.Children.IndexOf(rangeNavigator) + 1, panel);
    }

    private void DailyPointKeyDown(object sender, KeyRoutedEventArgs e)
    {
        if (e.Key == VirtualKey.F6 && OpenSelectedTooltip()) { e.Handled = true; return; }
        string? command = e.Key switch
        {
            VirtualKey.Left => "previous", VirtualKey.Right => "next",
            VirtualKey.Home => "first", VirtualKey.End => "last",
            VirtualKey.Escape => "clear", _ => null
        };
        if (command is not null && NavigateDailyPoint(command)) e.Handled = true;
    }

    private bool NavigateDailyPoint(string command)
    {
        if (rows.Length == 0 || !dailyPointButton.IsEnabled) return false;
        if (command == "clear") { ClearPinnedPoint(); HidePointer(); return true; }
        int last = rows.Length - 1;
        int firstVisible = Math.Clamp(left, 0, last), lastVisible = Math.Clamp(right, firstVisible, last);
        int current = ReferenceEquals(pinnedRows, rows) && pinnedTradeDate is not null
            ? Array.FindIndex(rows, row => Text(row, "tradeDate") == pinnedTradeDate) : -1;
        int target = command switch
        {
            "first" => 0, "last" => last,
            "previous" => current < 0 ? lastVisible : Math.Max(0, current - 1),
            "next" => current < 0 ? firstVisible : Math.Min(last, current + 1),
            "select" => current < 0 ? lastVisible : current,
            _ => -1
        };
        if (target < 0) return false;
        int span = lastVisible - firstVisible;
        if (right < left || target < firstVisible || target > lastVisible)
        {
            left = target < firstVisible ? target : Math.Max(0, target - span);
            right = Math.Min(last, left + span);
            Draw();
        }
        // Never select from reduced drawing samples or skip missing metrics.
        // The same daily row and surface are used by mouse and keyboard.
        HidePointer();
        PinPoint(rows[target]);
        return true;
    }

    private void UpdateDailyNavigation()
    {
        dailyPointButton.IsEnabled = rows.Length > 0;
        if (rows.Length == 0) ClearPinnedPoint();
    }

    private void ShowPinnedPointNavigation(JsonElement row)
    {
        string date = Text(row, "tradeDate");
        dailyPointLabel.Text = "逐日详情 · " + date;
        AutomationProperties.SetName(dailyPointButton, "逐日详情，已选 " + date);
        AutomationProperties.SetHelpText(selectedPointDetails, ProfessionalTooltip(row));
        dailyPointExpander.Header = "交易日详情 · " + date;
        dailyPointExpander.IsEnabled = true;
        dailyPointExpander.IsExpanded = true;
    }

    private void ClearPinnedPoint()
    {
        selectedPointDetails.Children.Clear();
        AutomationProperties.SetName(selectedPointDetails, "");
        AutomationProperties.SetHelpText(selectedPointDetails, "");
        pinnedTradeDate = pinnedContentKey = null;
        pinnedRows = null;
        dailyPointLabel.Text = "逐日详情 · 选择交易日";
        AutomationProperties.SetName(dailyPointButton, "逐日详情，选择交易日");
        dailyPointButton.IsEnabled = rows.Length > 0;
        dailyPointExpander.IsExpanded = false;
        dailyPointExpander.IsEnabled = false;
        dailyPointExpander.Header = "交易日详情";
    }
}
