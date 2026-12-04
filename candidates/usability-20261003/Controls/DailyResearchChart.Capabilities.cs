using GuanlanDesktop.Services;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;

namespace GuanlanDesktop.Controls;

public sealed partial class DailyResearchChart
{
    private ResearchMetricCapabilities? metricCapabilities;
    private readonly Dictionary<ComboBoxItem, object?> capabilityLabels = new();

    private bool CanPublishPreparedResponse(int version, bool background, long settingsRevision)
        => version == requestVersion && (!background || IsLoaded && dragX is null && touchGesture is null
            && settingsRefreshGuard.CanPublish(settingsRevision));

    private void ResetMetricCapabilities()
    {
        metricCapabilities = null;
        ApplyMetricCapabilities();
    }

    // Never remove or reorder dropdown choices: the saved selection and price-first
    // defaults have stable slots. UNKNOWN must remain queryable.
    private void ApplyMetricCapabilities()
    {
        bool wasReady = ready;
        ready = false;
        try
        {
            void Set(ComboBox box, ComboBoxItem item, ResearchCapability capability)
            {
                if (!capabilityLabels.ContainsKey(item)) capabilityLabels[item] = item.Content;
                var label = capabilityLabels[item];
                bool selected = ReferenceEquals(box.SelectedItem, item);
                bool unavailable = capability.State == ResearchCapabilityState.Unavailable;
                // A current selection stays in place and can be refreshed. The
                // dropdown documents unavailable alternatives instead of hiding history.
                item.IsEnabled = selected || !unavailable;
                item.Content = unavailable && !selected ? $"{label} · {capability.UnsupportedReason ?? "暂无日频数据"}" : label;
                ToolTipService.SetToolTip(item, capability.Notice);
                AutomationProperties.SetName(item, $"{label}；{capability.Notice}");
                AutomationProperties.SetItemStatus(item, capability.Notice);
            }
            foreach (ComboBoxItem item in metric.Items)
            {
                string field = (string)item.Tag;
                string key = ResearchMetricCapabilities.Metrics.First(m => m.Field == field).Key;
                // Existence of observed values is independent of PIT/rank/Band
                // eligibility and independent of the latest observation panel.
                Set(metric, item, metricCapabilities?[key].Raw ?? ResearchCapability.Unknown);
            }
            foreach (ComboBoxItem item in chartMode.Items)
            {
                var capability = metricCapabilities?.Mode((string)item.Tag) ?? ResearchCapability.Unknown;
                Set(chartMode, item, capability);
            }
            ApplyOverlayCapabilities();
        }
        finally { ready = wasReady; }
    }
}
