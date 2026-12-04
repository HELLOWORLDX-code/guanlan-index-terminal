using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Controls.Primitives;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Markup;
using Microsoft.UI.Xaml.Media;

namespace GuanlanDesktop.Controls;

/// <summary>One shared timeline: two edges resize, selected region pans.</summary>
internal sealed class ChartRangeNavigator : UserControl
{
    private readonly Canvas track = new() { Height = 38 };
    private readonly Border rail = new() { Height = 2, Background = Brush(65, 76, 92) };
    private readonly Thumb window = new();
    private readonly Thumb start = new();
    private readonly Thumb end = new();
    private readonly TextBlock firstDate = new() { FontSize = 13 };
    private readonly TextBlock lastDate = new() { FontSize = 13, HorizontalAlignment = HorizontalAlignment.Right };
    private int count, left, right, dragLeft, dragRight, dragCount;
    private double accumulated, dragWidth;
    private bool dragging;
    private double TrackWidth => Math.Max(1, ActualWidth - 32);
    internal event Action<int, int>? RangeChanged;

    internal ChartRangeNavigator()
    {
        var panel = new StackPanel { Spacing = 2 };
        var labels = new Grid { ColumnSpacing = 16 };
        labels.ColumnDefinitions.Add(new ColumnDefinition());
        labels.ColumnDefinitions.Add(new ColumnDefinition());
        Grid.SetColumn(lastDate, 1);
        firstDate.TextWrapping = lastDate.TextWrapping = TextWrapping.Wrap;
        lastDate.TextAlignment = TextAlignment.Right;
        labels.Children.Add(firstDate); labels.Children.Add(lastDate);
        panel.Children.Add(track); panel.Children.Add(labels); Content = panel;
        track.Children.Add(rail);
        window.Template = BuildTemplate("#25384A", "#476681", false);
        start.Template = end.Template = BuildTemplate("#26313F", "#9CAFBF", true);
        foreach (var thumb in new[] { window, start, end })
        {
            thumb.Height = 30; thumb.IsTabStop = true;
            track.Children.Add(thumb); Canvas.SetTop(thumb, 4);
        }
        start.Width = end.Width = 16;
        Wire(window, 0, "平移所选时间范围", "HistoryChartViewportWindow");
        Wire(start, -1, "调整开始日期", "HistoryChartViewportStart");
        Wire(end, 1, "调整结束日期", "HistoryChartViewportEnd");
        AutomationProperties.SetAutomationId(this, "HistoryChartRangeNavigator");
        ToolTipService.SetToolTip(window, "拖动中间平移区间 · 双击恢复全部历史");
        ToolTipService.SetToolTip(start, "拖动左边缘调整开始日期");
        ToolTipService.SetToolTip(end, "拖动右边缘调整结束日期");
        window.DoubleTapped += (_, e) => { RangeChanged?.Invoke(0, Math.Max(0, count - 1)); e.Handled = true; };
        SizeChanged += (_, _) => Layout();
    }

    private static SolidColorBrush Brush(byte r, byte g, byte b) => new(Windows.UI.Color.FromArgb(255, r, g, b));
    private static ControlTemplate BuildTemplate(string fill, string stroke, bool grip) => (ControlTemplate)XamlReader.Load(
        "<ControlTemplate xmlns='http://schemas.microsoft.com/winfx/2006/xaml/presentation' TargetType='Thumb'>" +
        $"<Border Background='{fill}' BorderBrush='{stroke}' BorderThickness='1' CornerRadius='2'>" +
        (grip ? "<Border Width='2' Height='12' Background='#DCE3EA' HorizontalAlignment='Center' VerticalAlignment='Center'/>" : "") +
        "</Border></ControlTemplate>");

    private void Wire(Thumb thumb, int edge, string name, string id)
    {
        AutomationProperties.SetName(thumb, name);
        AutomationProperties.SetAutomationId(thumb, id);
        AutomationProperties.SetHelpText(thumb,
            "左右方向键逐日调整，PageUp和PageDown按区间移动，Home和End跳至边界。");
        thumb.DragStarted += (_, _) =>
        {
            dragging = true; accumulated = 0;
            dragLeft = left; dragRight = right; dragCount = count; dragWidth = TrackWidth;
        };
        thumb.DragDelta += (_, e) =>
        {
            if (!dragging || count != dragCount) return;
            accumulated += e.HorizontalChange;
            var next = ChartRangeSelection.Resolve(dragCount, dragLeft, dragRight, accumulated, dragWidth, edge);
            Apply(next.Left, next.Right);
        };
        thumb.DragCompleted += (_, _) => dragging = false;
        thumb.KeyDown += (_, e) =>
        {
            string? command = e.Key switch
            {
                Windows.System.VirtualKey.Left => "previous",
                Windows.System.VirtualKey.Right => "next",
                Windows.System.VirtualKey.PageUp => "pagePrevious",
                Windows.System.VirtualKey.PageDown => "pageNext",
                Windows.System.VirtualKey.Home => "first",
                Windows.System.VirtualKey.End => "last",
                _ => null
            };
            if (command is null || count < 2) return;
            var next = ChartRangeSelection.Navigate(count, left, right, edge, command);
            Apply(next.Left, next.Right); e.Handled = true;
        };
    }

    private void Apply(int first, int last)
    {
        if (left == first && right == last) return;
        left = first; right = last; Layout(); RangeChanged?.Invoke(left, right);
    }

    internal void SetRange(int total, int first, int last, string firstLabel, string lastLabel)
    {
        if (total != count) dragging = false;
        count = Math.Max(0, total);
        (left, right) = ChartRangeSelection.Normalize(count, first, last);
        firstDate.Text = firstLabel; lastDate.Text = lastLabel;
        AutomationProperties.SetName(start, "开始日期 " + firstLabel);
        AutomationProperties.SetName(end, "结束日期 " + lastLabel);
        AutomationProperties.SetName(window, $"所选范围 {firstLabel} 至 {lastLabel}，拖动平移");
        IsEnabled = total > 1; Layout();
    }

    private void Layout()
    {
        double a = 16 + TrackWidth * left / Math.Max(1, count - 1);
        double b = 16 + TrackWidth * right / Math.Max(1, count - 1);
        rail.Width = TrackWidth; Canvas.SetLeft(rail, 16); Canvas.SetTop(rail, 18);
        // Keep even a one-day selection grabbable; handles retain separate hit areas.
        window.Width = Math.Max(4, b - a); Canvas.SetLeft(window, a);
        Canvas.SetLeft(start, a - 16); Canvas.SetLeft(end, b);
    }
}
