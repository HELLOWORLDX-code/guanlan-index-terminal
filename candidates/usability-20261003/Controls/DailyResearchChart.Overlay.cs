using GuanlanDesktop.Services;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;

namespace GuanlanDesktop.Controls;

public sealed partial class DailyResearchChart
{
    private readonly Dictionary<string, ToggleMenuFlyoutItem> overlayChoices = new(StringComparer.Ordinal);
    private MenuFlyoutItem? overlayDefaults;
    private AppBarButton? overlayButton;

    private void InitializeOverlayMenu(CommandBar toolbar)
    {
        overlayButton = new AppBarButton { Label = "叠加指标", Icon = new SymbolIcon(Symbol.Add), DynamicOverflowOrder = 2 };
        AutomationProperties.SetAutomationId(overlayButton, "HistoryOverlayMetrics");
        var overlayMenu = new MenuFlyout();
        overlayDefaults = new MenuFlyoutItem { Text = "点位 + PE-TTM + PB" };
        overlayDefaults.Click += (_, _) =>
        {
            foreach (var entry in OverlayMetrics) hiddenSeries.Add(entry.Key);
            hiddenSeries.Remove("pe_ttm"); hiddenSeries.Remove("pb"); hiddenSeries.Remove("closePrice");
            EnterOverlay(); SaveSettings();
        };
        overlayMenu.Items.Add(overlayDefaults);
        overlayMenu.Items.Add(new MenuFlyoutSeparator());
        foreach (var pair in new[] { (Key: "closePrice", Label: "指数点位（右轴）") }
            .Concat(OverlayMetrics.Select(m => (m.Key, Label: m.Label + "（分位）"))))
        {
            var choice = new ToggleMenuFlyoutItem { Text = pair.Label };
            AutomationProperties.SetAutomationId(choice, "HistoryOverlay_" + pair.Key);
            choice.Click += (_, _) =>
            {
                if (choice.IsChecked) hiddenSeries.Remove(pair.Key); else hiddenSeries.Add(pair.Key);
                if (SelectedTag(chartMode) == "comparison") RequestDraw(); else EnterOverlay();
                SaveSettings();
            };
            overlayChoices.Add(pair.Key, choice);
            overlayMenu.Items.Add(choice);
        }
        overlayMenu.Opening += (_, _) => ApplyOverlayCapabilities();
        overlayButton.Flyout = overlayMenu;
        toolbar.PrimaryCommands.Add(overlayButton);
        ApplyOverlayCapabilities();
    }

    private ResearchCapability OverlayCapability(string key)
    {
        // Evidence belongs to the whole published query, not its last row or
        // current zoom. A compact raw response cannot disprove other ranks.
        if (key == "closePrice" || metricCapabilities is null
            || SelectedTag(chartMode) != "comparison"
            || metricCapabilities.Scope != new ResearchCapabilityScope(code, queryStart, queryEnd,
                SourceMetric, "comparison", SelectedTag(horizon), SelectedTag(perspective), false))
            return ResearchCapability.Unknown;
        return metricCapabilities[key].Percentile;
    }

    private void ApplyOverlayCapabilities()
    {
        int hidden = 0;
        foreach (var (key, choice) in overlayChoices)
        {
            var capability = OverlayCapability(key);
            bool unavailable = capability.State == ResearchCapabilityState.Unavailable;
            choice.Visibility = unavailable ? Visibility.Collapsed : Visibility.Visible;
            choice.IsChecked = !hiddenSeries.Contains(key);
            if (unavailable) hidden++;
            string notice = key == "closePrice" ? "指数点位使用右轴，不是估值分位" : capability.Notice;
            ToolTipService.SetToolTip(choice, notice);
            AutomationProperties.SetName(choice, choice.Text);
            AutomationProperties.SetItemStatus(choice, notice);
        }
        // Availability never edits persisted choices. Even a temporarily absent
        // PE/PB remains in the user's preferred combination for a future query.
        if (overlayDefaults is not null)
        {
            var labels = new List<string> { "点位" };
            if (OverlayCapability("pe_ttm").State != ResearchCapabilityState.Unavailable) labels.Add("PE-TTM");
            if (OverlayCapability("pb").State != ResearchCapabilityState.Unavailable) labels.Add("PB");
            overlayDefaults.Text = "常用组合：" + string.Join(" + ", labels);
            AutomationProperties.SetName(overlayDefaults, overlayDefaults.Text);
            const string presetNotice = "保留点位、PE-TTM、PB 的组合偏好；本次仅绘制有数据的曲线。";
            ToolTipService.SetToolTip(overlayDefaults, presetNotice);
            AutomationProperties.SetHelpText(overlayDefaults, presetNotice);
        }
        if (overlayButton is not null)
        {
            string notice = hidden > 0
                ? "仅列出本次查询可绘制的分位；原始指标仍可在“原始数值”中查看。"
                : "选择叠加的估值分位；尚未确认的指标可选择后查询。";
            ToolTipService.SetToolTip(overlayButton, notice);
            AutomationProperties.SetHelpText(overlayButton, notice);
        }
    }
}
