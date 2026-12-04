using System.Text.Json;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Automation;

namespace GuanlanDesktop.Controls;

public sealed partial class DailyResearchChart
{
    private readonly Grid snapshotGrid = new() { ColumnSpacing = 24, RowSpacing = 14,
        Padding = new Thickness(0, 12, 0, 12), BorderThickness = new Thickness(0, 1, 0, 1),
        BorderBrush = Hex("#293545"), Margin = new Thickness(0, 0, 0, 2) };
    private readonly TextBlock snapshotDate = new();
    private readonly TextBlock snapshotPrice = new();
    private readonly TextBlock snapshotMetric = new();
    private readonly TextBlock snapshotPercentile = new();
    private readonly TextBlock snapshotComposite = new();
    private readonly TextBlock snapshotState = new();
    private readonly TextBlock snapshotMetricLabel = new();
    private readonly TextBlock snapshotBasis = new() { FontSize = 12, TextWrapping = TextWrapping.Wrap };
    private bool snapshotPriceMetric = true;
    private bool snapshotValuation;
    private bool snapshotCompositeAvailable;
    private bool snapshotPercentileAvailable;
    private readonly Button restoreHistory = new() { Content = "恢复全部历史", Visibility = Visibility.Collapsed,
        HorizontalAlignment = HorizontalAlignment.Left };
    private readonly ProgressBar percentilePosition = new() { Minimum = 0, Maximum = 100, Height = 5, Margin = new Thickness(0, 8, 0, 0) };

    /// <summary>One responsive data strip, not a card wall or a prose summary.</summary>
    private void InitializeSnapshot()
    {
        var values = new[] { snapshotDate, snapshotPrice, snapshotMetric, snapshotPercentile, snapshotState, snapshotComposite };
        var labels = new[] { "查看区间末日", "收盘点位", "指标", "指标历史分位", "估值状态", "综合估值分位" };
        for (int i = 0; i < values.Length; i++)
        {
            var column = new StackPanel { Spacing = 6 };
            var label = i == 2 ? snapshotMetricLabel : new TextBlock();
            label.Text = labels[i]; label.FontSize = 13; label.Foreground = Secondary;
            values[i].FontSize = i == 0 || i == 4 ? 17 : 28;
            values[i].Foreground = Primary; values[i].Text = "—";
            values[i].TextWrapping = TextWrapping.Wrap;
            AutomationProperties.SetAutomationId(values[i], "ChartSnapshot" + new[] { "Date", "Price", "Metric", "Percentile", "State", "Composite" }[i]);
            column.Children.Add(label); column.Children.Add(values[i]);
            if (i == 3) column.Children.Add(percentilePosition);
            if (i == 4) { snapshotBasis.Foreground = Secondary; column.Children.Add(snapshotBasis); }
            snapshotGrid.Children.Add(column);
        }
        snapshotGrid.SizeChanged += (_, _) => LayoutSnapshot();
        AutomationProperties.SetAutomationId(restoreHistory, "RestoreSingleDayHistory");
        restoreHistory.Click += (_, _) => RestoreFullHistory();
        LayoutSnapshot();
    }

    private void LayoutSnapshot()
    {
        var visible = ChartSnapshotLayout.VisibleCells(snapshotPriceMetric, snapshotValuation, snapshotCompositeAvailable, snapshotPercentileAvailable);
        int count = MetricStripLayout.Columns(snapshotGrid.ActualWidth, visible.Length);
        snapshotGrid.ColumnDefinitions.Clear(); snapshotGrid.RowDefinitions.Clear();
        for (int i = 0; i < count; i++) snapshotGrid.ColumnDefinitions.Add(new ColumnDefinition());
        for (int i = 0; i < (visible.Length + count - 1) / count; i++) snapshotGrid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        for (int i = 0; i < snapshotGrid.Children.Count; i++)
        {
            var cell = (FrameworkElement)snapshotGrid.Children[i];
            int position = Array.IndexOf(visible, i);
            cell.Visibility = position < 0 ? Visibility.Collapsed : Visibility.Visible;
            if (position >= 0) { Grid.SetColumn(cell, position % count); Grid.SetRow(cell, position / count); }
        }
    }

    private void ClearSnapshot()
    {
        foreach (var value in new[] { snapshotDate, snapshotPrice, snapshotMetric, snapshotPercentile, snapshotState, snapshotComposite }) value.Text = "—";
        snapshotCompositeAvailable = snapshotPercentileAvailable = false;
        LayoutSnapshot();
        snapshotBasis.Text = "";
        restoreHistory.Visibility = Visibility.Collapsed;
        percentilePosition.Visibility = Visibility.Collapsed;
    }

    private void UpdateSnapshot(JsonElement row, bool valuationAvailable = true)
    {
        snapshotDate.Text = Text(row, "tradeDate");
        snapshotPrice.Text = Format(row, "closePrice");
        snapshotMetricLabel.Text = ((ComboBoxItem)metric.SelectedItem).Content.ToString();
        var unit = SourceMetric is "dividend_yield" or "composite" ? "%" : SourceMetric == "close" ? "" : "x";
        bool comparison = SelectedTag(chartMode) == "comparison";
        snapshotMetric.Text = comparison && SourceMetric == "composite"
            ? ChartComparisonAvailability.CompositeText(row) : Format(row, "metricValue", unit);
        var comparisonStateRank = comparison
            ? ChartComparisonAvailability.StateRank(row, SourceMetric, hiddenSeries) : null;
        // Raw observations and price levels must never acquire a valuation label.
        bool valuation = valuationAvailable && !IsRawObservation
            && (SourceMetric != "close" || SelectedTag(chartMode) == "price_state")
            && (!comparison || comparisonStateRank.HasValue);
        bool priceMetric = ChartComparisonAvailability.PriceOnlySnapshot(
            SelectedTag(chartMode), SourceMetric, valuationAvailable, valuation);
        if (snapshotPriceMetric != priceMetric || snapshotValuation != valuation)
        {
            snapshotPriceMetric = priceMetric; snapshotValuation = valuation;
            LayoutSnapshot();
        }
        var percentile = valuation ? comparison ? comparisonStateRank
            : Number(row, SourceMetric == "close" ? "statePercentile" : "percentile") : null;
        var composite = valuation && SourceMetric is not ("close" or "composite")
            ? comparison ? hiddenSeries.Contains("composite") ? null
                : ChartComparisonAvailability.Rank(row, "composite")
                : Number(row, "compositePercentile") : null;
        bool compositeAvailable = composite.HasValue;
        if (snapshotCompositeAvailable != compositeAvailable || snapshotPercentileAvailable != percentile.HasValue)
        {
            snapshotCompositeAvailable = compositeAvailable;
            snapshotPercentileAvailable = percentile.HasValue;
            LayoutSnapshot();
        }
        snapshotPercentile.Text = percentile.HasValue ? $"{percentile.Value:F2}%" : "—";
        percentilePosition.Visibility = percentile.HasValue ? Visibility.Visible : Visibility.Collapsed;
        if (percentile.HasValue) percentilePosition.Value = percentile.Value;
        snapshotComposite.Text = composite.HasValue ? $"{composite.Value:F2}%" : "—";
        snapshotState.Text = percentile.HasValue ? Text(row, "valuationDetailLevel") : valuation ? "数据不足" : "原始数据";
        if (valuation)
        {
            var details = new List<string>
            {
                $"{((ComboBoxItem)horizon.SelectedItem).Content} · {((ComboBoxItem)perspective.SelectedItem).Content}"
            };
            if (row.TryGetProperty("bandPosition", out var position) && position.ValueKind == JsonValueKind.Object)
            {
                var label = Text(position, "label");
                if (label != "—") details.Add(label);
            }
            if (Number(row, "distanceToNextBoundary") is { } distance)
                details.Add($"距下一估值档 {distance:F2} 个分位点");
            var publication = GuanlanDesktop.Services.LatestPublicationNotice.Read(
                chartResponse, Text(row, "tradeDate"));
            if (!string.IsNullOrWhiteSpace(publication)) details.Add(publication);
            details.Add(GuanlanDesktop.Services.LatestDataCompleteness.Read(chartResponse));
            snapshotBasis.Text = string.Join(" · ", details);
        }
        else snapshotBasis.Text = "";
        ToolTipService.SetToolTip(snapshotGrid, summary.Text);
    }
}
