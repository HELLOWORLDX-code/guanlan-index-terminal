using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Input;
using Microsoft.UI.Xaml.Media;
using Windows.System;

namespace GuanlanDesktop.Controls;

public sealed partial class DailyResearchChart
{
    private readonly Grid plotHost = new();
    private readonly Grid tooltipSurface = new() { RowSpacing = 8 };
    private readonly TextBlock tooltipHint = new() { FontSize = 12, TextWrapping = TextWrapping.Wrap };
    private readonly Button tooltipClose = new() { Content = "关闭", Visibility = Visibility.Collapsed,
        UseSystemFocusVisuals = true, VerticalAlignment = VerticalAlignment.Top };
    private readonly ScrollViewer tooltipViewport = new() { IsTabStop = false, UseSystemFocusVisuals = true,
        VerticalScrollBarVisibility = ScrollBarVisibility.Visible,
        HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled,
        IsVerticalScrollChainingEnabled = false, IsHorizontalScrollChainingEnabled = false,
        ZoomMode = ZoomMode.Disabled };
    private bool tooltipLocked, tooltipKeyboardOpened;
    private double measuredTooltipLimit = -1;

    private void InitializeTooltipSurface()
    {
        // A sibling overlay has no route through plot: scrolling, tapping,
        // dragging the thumb and touch manipulation cannot pan/zoom the chart.
        plotHost.Children.Add(plot);
        plotHost.Children.Add(tooltip);
        tooltipSurface.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        tooltipSurface.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) });
        var heading = new Grid { ColumnSpacing = 8 };
        heading.ColumnDefinitions.Add(new ColumnDefinition());
        heading.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        heading.Children.Add(tooltipHint);
        Grid.SetColumn(tooltipClose, 1); heading.Children.Add(tooltipClose);
        tooltipSurface.Children.Add(heading);
        tooltipViewport.Content = tooltipBody;
        Grid.SetRow(tooltipViewport, 1); tooltipSurface.Children.Add(tooltipViewport);
        AutomationProperties.SetAutomationId(tooltipViewport, "HistoryChartHoverDetails");
        AutomationProperties.SetName(tooltipViewport, "当前交易日完整悬浮详情");
        AutomationProperties.SetHelpText(tooltipViewport, "上下键或PageUp、PageDown滚动；Tab切换关闭按钮；Escape关闭并返回逐日详情入口。");
        AutomationProperties.SetAutomationId(tooltipClose, "HistoryChartCloseHoverDetails");
        tooltipClose.Click += (_, _) => CloseInteractiveTooltip();
        tooltipSurface.AddHandler(UIElement.KeyDownEvent, new KeyEventHandler(TooltipKeyDown), true);
        tooltipSurface.LostFocus += (_, _) =>
        {
            if (tooltipLocked && !TooltipOwnsFocus()) HidePointer();
        };
        ResetTooltipInteraction();
    }

    private bool TooltipOwnsFocus()
    {
        if (XamlRoot is null) return false;
        var focused = FocusManager.GetFocusedElement(XamlRoot) as DependencyObject;
        while (focused is not null)
        {
            if (ReferenceEquals(focused, tooltipSurface)) return true;
            focused = VisualTreeHelper.GetParent(focused);
        }
        return false;
    }

    private void TooltipKeyDown(object sender, KeyRoutedEventArgs e)
    {
        if (e.Key != VirtualKey.Escape || !tooltipLocked) return;
        CloseInteractiveTooltip(returnFocus: true);
        e.Handled = true;
    }

    private void CloseInteractiveTooltip(bool returnFocus = false)
    {
        bool restore = returnFocus || tooltipKeyboardOpened || TooltipOwnsFocus();
        HidePointer();
        if (restore && dailyPointButton.IsEnabled) dailyPointButton.Focus(FocusState.Keyboard);
    }

    private void ResetTooltipInteraction()
    {
        tooltipLocked = tooltipKeyboardOpened = false;
        tooltip.IsHitTestVisible = false;
        tooltipViewport.IsTabStop = false;
        tooltipClose.Visibility = Visibility.Collapsed;
        tooltipHint.Text = "单击图表或 F6 停留阅读完整数据";
        AutomationProperties.SetName(tooltipBody, "");
        AutomationProperties.SetName(tooltip, "");
        lastTooltipContent = "";
    }

    private void LockTooltip(bool keyboard)
    {
        if (tooltip.Visibility != Visibility.Visible) return;
        CancelMouseDrag();
        tooltipLocked = true;
        tooltipKeyboardOpened = keyboard;
        tooltip.IsHitTestVisible = true;
        tooltipViewport.IsTabStop = true;
        tooltipClose.Visibility = Visibility.Visible;
        tooltipHint.Text = "完整交易日数据 · 滚动查看 · Esc 关闭";
        if (keyboard) tooltipViewport.Focus(FocusState.Keyboard);
    }

    private bool OpenSelectedTooltip()
    {
        if (!NavigateDailyPoint("select")) return false;
        int index = Array.FindIndex(rows, row => Text(row, "tradeDate") == pinnedTradeDate);
        if (index < 0) return false;
        UpdateStructuredTooltip(rows[index]);
        if (!PositionTooltip(ChartX(index)))
        {
            dailyPointLabel.Text = "逐日详情 · " + pinnedTradeDate + "（绘图区较小，请查看下方详情）";
            return false;
        }
        vertical.X1 = vertical.X2 = ChartX(index); vertical.Y1 = 20; vertical.Y2 = 370;
        vertical.Visibility = Visibility.Visible;
        LockTooltip(keyboard: true);
        return true;
    }

    private static string TooltipDataStatus(string status) => status switch
    {
        "normal" => "数据正常", "pending" => "质量待核验", "restricted" => "数据受限",
        "missing" => "数据缺失", _ => "状态待核验"
    };
}
