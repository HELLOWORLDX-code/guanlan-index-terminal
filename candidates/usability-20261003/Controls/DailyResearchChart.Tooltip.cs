using System.Text.Json;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;

namespace GuanlanDesktop.Controls;

public sealed partial class DailyResearchChart
{
    private readonly StackPanel tooltipBody = new() { Spacing = 10 };
    private readonly StackPanel selectedPointDetails = new() { Spacing = 10, MaxWidth = 520,
        HorizontalAlignment = HorizontalAlignment.Stretch };
    private string lastTooltipContent = "";
    private string measuredTooltipContent = "";
    private double measuredTooltipWidth = -1, measuredTooltipHeight;
    private string? pinnedTradeDate;
    // A pending background query changes requestVersion before publication.
    // Keep selection bound to the actually displayed batch until it is replaced.
    private JsonElement[]? pinnedRows;
    private string? pinnedContentKey;

    private string PinnedContentKey() => $"{requestVersion}|{SelectedTag(chartMode)}|{SourceMetric}|{lightTheme}|" +
        $"{Math.Round(selectedPointDetails.ActualWidth)}|{string.Join(",", hiddenSeries.OrderBy(key => key, StringComparer.Ordinal))}";

    private void PinPoint(JsonElement row)
    {
        pinnedTradeDate = Text(row, "tradeDate");
        pinnedRows = rows;
        PopulatePointSurface(row, selectedPointDetails, pinned: true);
        pinnedContentKey = PinnedContentKey();
        ShowPinnedPointNavigation(row);
    }

    private void RefreshPinnedPoint()
    {
        if (pinnedTradeDate is null) return;
        if (!ReferenceEquals(pinnedRows, rows) || selectedPointDetails.Children.Count == 0
            || !dateIndex.TryGetValue(pinnedTradeDate, out var index) || index >= rows.Length)
        {
            ClearPinnedPoint();
            return;
        }
        var key = PinnedContentKey();
        if (pinnedContentKey == key) return;
        PopulatePointSurface(rows[index], selectedPointDetails, pinned: true);
        AutomationProperties.SetHelpText(selectedPointDetails, ProfessionalTooltip(rows[index]));
        pinnedContentKey = key;
    }

    /// <summary>Measure only after data/width changes, not on every pointer pixel.</summary>
    private bool PositionTooltip(double anchorX)
    {
        double width = ChartTooltipPlacement.Width(plot.ActualWidth, SelectedTag(chartMode) == "valuation_band");
        double limit = ChartTooltipPlacement.Height(plot.ActualHeight);
        // Below this reading budget, the keyboard-accessible fixed daily
        // panel remains available. Never create a negative/infinite viewport.
        if (plot.ActualWidth < 240 || limit < 164) { HidePointer(); return false; }
        tooltip.Width = width;
        tooltip.Height = tooltip.MaxHeight = limit;
        tooltipHint.Foreground = Hex(PlotPalette.Muted);
        tooltip.Visibility = Visibility.Visible;
        if (measuredTooltipWidth != width || measuredTooltipLimit != limit || measuredTooltipContent != lastTooltipContent)
        {
            tooltip.Measure(new Windows.Foundation.Size(width, limit));
            measuredTooltipWidth = width;
            measuredTooltipLimit = limit;
            measuredTooltipContent = lastTooltipContent;
            measuredTooltipHeight = limit;
        }
        var at = ChartTooltipPlacement.Place(plot.ActualWidth, plot.ActualHeight,
            anchorX, width, measuredTooltipHeight);
        tooltip.Margin = new Thickness(at.Left, at.Top, 0, 0);
        return true;
    }

    /// <summary>
    /// A divided, aligned reading surface. Values always come from the original
    /// daily row. Full provenance is visible in this same scrollable surface.
    /// Reuse the visual tree while moving within the same trading day.
    /// </summary>
    private void UpdateStructuredTooltip(JsonElement row)
    {
        tooltipText.Text = ProfessionalTooltip(row);
        AutomationProperties.SetName(tooltip, tooltipText.Text);
        var key = row.GetRawText() + tooltipText.Text + lightTheme + ChartTooltipPlacement.Width(plot.ActualWidth,
            SelectedTag(chartMode) == "valuation_band");
        if (lastTooltipContent == key) return;
        lastTooltipContent = key;
        PopulatePointSurface(row, tooltipBody);
        // Only a new day/content resets the scroll position, not pointer pixels.
        tooltipViewport.ChangeView(null, 0, null, disableAnimation: true);
    }

    /// <summary>One layout for hover and pinned data; never reconstruct values from text.</summary>
    private void PopulatePointSurface(JsonElement row, StackPanel body, bool pinned = false)
    {
        body.Children.Clear();
        // Band contains five financial readouts. Reflow with unchanged type;
        // full content can scroll within the finite surface.
        bool compactBand = !pinned && SelectedTag(chartMode) == "valuation_band";
        body.Spacing = compactBand ? 7 : 12;
        // Hover width includes the Border's padding; pinned content does not.
        // Use usable width when choosing columns, never shrink financial text.
        double contentWidth = pinned ? selectedPointDetails.ActualWidth
            : Math.Max(1, ChartTooltipPlacement.Width(plot.ActualWidth,
                SelectedTag(chartMode) == "valuation_band") - tooltip.Padding.Left - tooltip.Padding.Right - 20);
        bool narrow = contentWidth < 300;
        var surfacePalette = ChartThemePalette.For(lightTheme && !pinned);
        var muted = Hex(surfacePalette.Muted);
        TextBlock Label(string text, double size = 13, bool secondary = false) => new()
        {
            Text = text, FontSize = size, Foreground = secondary ? muted : Hex(surfacePalette.Text),
            TextWrapping = TextWrapping.Wrap
        };
        void Divider() => body.Children.Add(new Border
        {
            Height = 1, Background = Hex(lightTheme ? "#DDE2E9" : "#354255")
        });
        var heading = new Grid { ColumnSpacing = 12, RowSpacing = 4 };
        heading.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        if (narrow) heading.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        heading.ColumnDefinitions.Add(new ColumnDefinition());
        heading.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        var indexName = Label(name, 16);
        indexName.FontWeight = Microsoft.UI.Text.FontWeights.SemiBold;
        heading.Children.Add(indexName);
        var date = Label(Text(row, "tradeDate"), 13, true);
        Grid.SetColumn(date, narrow ? 0 : 1);
        if (narrow) Grid.SetRow(date, 1);
        heading.Children.Add(date);
        body.Children.Add(heading);
        var price = new Grid { ColumnSpacing = 12, RowSpacing = 4 };
        price.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        if (narrow) price.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        price.ColumnDefinitions.Add(new ColumnDefinition());
        price.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        price.Children.Add(Label("收盘 · " + code, 12, true));
        var close = Label(Format(row, "closePrice") + " 点", 24);
        close.FontWeight = Microsoft.UI.Text.FontWeights.SemiBold;
        Grid.SetColumn(close, narrow ? 0 : 1);
        if (narrow) Grid.SetRow(close, 1);
        price.Children.Add(close);
        body.Children.Add(price);
        Divider();

        void MetricRow(string label, string value, double? rank, string? color = null)
        {
            var section = new StackPanel { Spacing = 6 };
            var line = new Grid { ColumnSpacing = 10 };
            line.ColumnDefinitions.Add(new ColumnDefinition());
            if (!narrow) line.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            line.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(76) });
            line.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            if (narrow) line.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            var title = Label(label);
            if (color is not null) title.Foreground = Hex(ChartThemePalette.Series(color, lightTheme && !pinned));
            line.Children.Add(title);
            var number = Label(value, 16);
            number.HorizontalAlignment = narrow ? HorizontalAlignment.Left : HorizontalAlignment.Right;
            Grid.SetColumn(number, narrow ? 0 : 1);
            if (narrow) { Grid.SetColumnSpan(title, 2); Grid.SetRow(number, 1); }
            line.Children.Add(number);
            var percentile = Label(rank is {} p ? $"{p:F2}%" : "—", 13, true);
            percentile.HorizontalAlignment = HorizontalAlignment.Right;
            Grid.SetColumn(percentile, narrow ? 1 : 2);
            if (narrow) Grid.SetRow(percentile, 1);
            line.Children.Add(percentile);
            section.Children.Add(line);
            if (rank is >= 0 and <= 100)
            {
                var bar = new ProgressBar { Minimum = 0, Maximum = 100, Value = rank.Value,
                    Height = 3, Foreground = Hex(ChartThemePalette.Series(color ?? "#55A4FF", lightTheme && !pinned)) };
                AutomationProperties.SetName(bar, $"{label} 昂贵分位 {rank:F2}%");
                section.Children.Add(bar);
            }
            body.Children.Add(section);
        }

        var mode = SelectedTag(chartMode);
        bool valuation = !IsRawObservation && (SourceMetric != "close" || mode == "price_state");
        if (mode == "comparison")
            valuation = ChartComparisonAvailability.StateRank(row, SourceMetric, hiddenSeries) is not null;
        if (mode == "comparison")
        {
            var agreement = ChartMetricAgreement.Build(row, Levels, hiddenSeries);
            body.Children.Add(Label(agreement.Heading, 14));
            if (!string.IsNullOrEmpty(agreement.Details))
                body.Children.Add(Label(agreement.Details, 12, true));
            body.Children.Add(Label("指标 / 数值 / 历史分位", 12, true));
            foreach (var m in OverlayMetrics.Where(m => !hiddenSeries.Contains(m.Key)))
            {
                var rank = ChartComparisonAvailability.Rank(row, m.Key);
                var value = m.Key == "composite" ? ChartComparisonAvailability.CompositeText(row)
                    : Format(row, m.Field, m.Key == "dividend_yield" ? "%" : "x");
                MetricRow(m.Label, value, rank, m.Color);
            }
        }
        else if (SourceMetric != "close")
        {
            MetricRow(((ComboBoxItem)metric.SelectedItem).Content.ToString() ?? "指标",
                Format(row, "metricValue", SourceMetric is "dividend_yield" or "composite" ? "%" : "x"),
                valuation ? Number(row, "percentile") : null);
            // An invalid observation is still a real daily observation. Keep its
            // value/reason visible on hover as well as pinned; do not promote the
            // raw value into metricValue, a percentile or a valuation band.
            if (Number(row, "metricValue") is null && Number(row, "metricRawValue") is not null)
                body.Children.Add(Label("原始指标 · " + Format(row, "metricRawValue",
                    SourceMetric is "dividend_yield" or "composite" ? "%" : "x") + "（不参与估值计算）", 13, true));
            if (row.TryGetProperty("missingReason", out var selectedReasons)
                && selectedReasons.ValueKind == JsonValueKind.Object
                && selectedReasons.TryGetProperty(SourceMetric, out var selectedReason)
                && selectedReason.ValueKind == JsonValueKind.String
                && selectedReason.GetString() is { } reasonText
                && !string.IsNullOrWhiteSpace(reasonText) && reasonText != "—")
                body.Children.Add(Label(reasonText, 13, true));
            if (valuation && SourceMetric != "composite")
                MetricRow("综合估值", Format(row, "compositePercentile", "%"), Number(row, "compositePercentile"));
        }
        else if (mode == "price_state")
            MetricRow("综合估值", Format(row, "statePercentile", "%"), Number(row, "statePercentile"));

        if (mode == "valuation_band" && ChartBandRuns.Read(0, row) is not null)
        {
            Divider();
            // Price brackets are calculated by the backend, not inferred from
            // percentile ranks (the two can differ with tied observations).
            if (row.TryGetProperty("bandPosition", out var position)
                && position.ValueKind == JsonValueKind.Object)
            {
                if (!compactBand) body.Children.Add(Label("所在估值带", 12, true));
                body.Children.Add(Label(Text(position, "label"), 16));
                var distances = new Grid { ColumnSpacing = 16 };
                distances.ColumnDefinitions.Add(new ColumnDefinition());
                distances.ColumnDefinitions.Add(new ColumnDefinition());
                void Distance(string key, string caption, int column)
                {
                    if (Number(position, key) is not {} points) return;
                    var cell = new StackPanel { Spacing = 2 };
                    cell.Children.Add(Label(caption, 12, true));
                    cell.Children.Add(Label($"{points:N2} 点", 14));
                    Grid.SetColumn(cell, column); distances.Children.Add(cell);
                }
                Distance("distanceToLowerPoints", "距下方线", 0);
                Distance("distanceToUpperPoints", "距上方线", 1);
                body.Children.Add(distances);
                Divider();
            }
            var bandGrid = new Grid { ColumnSpacing = 16, RowSpacing = 10 };
            int columns = ChartTooltipPlacement.BandColumns(contentWidth);
            for (int c = 0; c < columns; c++) bandGrid.ColumnDefinitions.Add(new ColumnDefinition());
            int ordinal = 0;
            foreach (var q in new[] { "q10", "q30", "q50", "q70", "q90" })
            {
                if (ordinal % columns == 0) bandGrid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
                var cell = new StackPanel { Spacing = 2 };
                cell.Children.Add(Label(q[1..] + "% 估值线", 12, true));
                cell.Children.Add(Label(ChartBandRuns.Value(row, q)!.Value.ToString("N2") + " 点", 14));
                Grid.SetColumn(cell, ordinal % columns); Grid.SetRow(cell, ordinal / columns);
                bandGrid.Children.Add(cell); ordinal++;
            }
            body.Children.Add(bandGrid);
        }
        else if (mode == "valuation_band")
        {
            Divider();
            body.Children.Add(Label(BandUnavailableText(row), 14, true));
        }
        Divider();
        if (valuation)
        {
            var conclusion = Text(row, "valuationDetailLevel");
            if (!string.IsNullOrWhiteSpace(conclusion) && conclusion != "—")
                body.Children.Add(Label(conclusion, 14));
            body.Children.Add(Label($"{((ComboBoxItem)horizon.SelectedItem).Content} · {(SelectedTag(perspective) == "pit" ? "当时视角" : "当前视角")}", 12, true));
        }
        string state = Text(row, "dataStatus");
        string quality = state switch { "normal" => "", "pending" => "质量待核验 · ",
            "restricted" => "数据受限 · ", "missing" => "数据缺失 · ", _ => "状态待核验 · " };
        body.Children.Add(Label(quality + (pinned ? "已固定交易日" : "单击图表停留阅读"), 12, true));
        {
            // These fields belong to the daily tooltip itself, not only UIA or
            // the pinned panel. The latter may still collapse its metadata.
            var metadata = new StackPanel { Spacing = 12 };
            void Detail(string title, string value)
            {
                if (string.IsNullOrWhiteSpace(value) || value == "—") return;
                var line = new Grid { ColumnSpacing = 16 };
                line.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(84) });
                line.ColumnDefinitions.Add(new ColumnDefinition());
                line.Children.Add(Label(title, 13, true));
                var content = Label(value, 14); content.IsTextSelectionEnabled = pinned;
                Grid.SetColumn(content, 1); line.Children.Add(content); metadata.Children.Add(line);
            }
            Detail("数据来源", Text(row, "dataSource"));
            Detail("来源日期", Text(row, "sourceDate"));
            Detail("更新时间", Text(row, "updatedAt"));
            Detail("数据状态", TooltipDataStatus(state));
            Detail("统计周期", ((ComboBoxItem)horizon.SelectedItem).Content.ToString() ?? "");
            Detail("计算口径", IsRawObservation ? "原始日频观察，不参与估值计算"
                : ((ComboBoxItem)perspective.SelectedItem).Content.ToString() ?? "");
            if (!IsRawObservation && Number(row, "compositePercentile") is not null)
                Detail("综合分位", Format(row, "compositePercentile", "%"));
            if (!IsRawObservation) Detail("计算说明", Text(row, "calculationReason"));
            if (mode == "valuation_band") Detail("所在估值带", BandPositionText(row));
            if (Number(row, "metricValue") is null && Number(row, "metricRawValue") is {} original)
                Detail("原始指标", $"{original:N2}（不参与估值计算）");
            if (row.TryGetProperty("missingReason", out var reasons) && reasons.ValueKind == JsonValueKind.Object
                && reasons.TryGetProperty(SourceMetric, out var reason) && reason.ValueKind == JsonValueKind.String)
                Detail("缺失原因", reason.GetString() ?? "");
            if (pinned)
                body.Children.Add(new Expander { Header = "来源与计算说明", Content = metadata,
                    HorizontalAlignment = HorizontalAlignment.Stretch });
            else body.Children.Add(metadata);
            AutomationProperties.SetName(body, (pinned ? "已固定交易日 " : "交易日完整数据 ") + Text(row, "tradeDate"));
        }
        // No financial fields are truncated, reconstructed, or synthesized.
    }
}
