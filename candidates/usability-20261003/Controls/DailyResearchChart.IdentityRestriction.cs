using GuanlanDesktop.Services;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;

namespace GuanlanDesktop.Controls;

public sealed partial class DailyResearchChart
{
    private UIElement? unrestrictedIdentityContent;

    // Called by the native selection gate before any LoadIndex. Do not persist
    // the held identity as a chart code: settings/timer callbacks must see blank.
    public void ShowIdentityRestriction()
    {
        ++requestVersion;
        queryCancellation?.Cancel();
        queryCancellation = null;
        code = name = "";
        queryInProgress = false;
        redrawTimer?.Stop();
        localRefreshTimer?.Stop();
        CancelMouseDrag();
        touchGesture = null;
        plot.ReleasePointerCaptures();
        rows = []; calendarBreaks = []; dateCache = new([]); chartResponse = default;
        ResetMetricCapabilities();
        left = 0; right = -1; queryStart = queryEnd = null;
        HidePointer();
        tooltipText.Text = lastTooltipContent = measuredTooltipContent = "";
        tooltipBody.Children.Clear();
        AutomationProperties.SetName(tooltip, "");
        ToolTipService.SetToolTip(snapshotGrid, null);
        plot.Children.Clear(); regimeStrip.Children.Clear();
        rangeNavigator.SetRange(0, 0, 0, "—", "—");
        ClearSnapshot();
        SetAssessmentPlan(null);
        ClearPinnedPoint(); metricCoverageBody.Children.Clear();
        latestMetricsPanel.Children.Clear(); latestMetricsDetails.Children.Clear();
        latestPerformancePanel.Children.Clear(); statisticsBody.Children.Clear();
        locatedSegment = -1;
        summary.Text = regimeSummary.Text = readout.Text = latestObservationText.Text = latestObservationDetails.Text = "";
        latestValuationReadout.Text = regimeStatisticsText.Text = methodHeading.Text = "";
        latestObservationExpander.IsExpanded = regimeStatisticsExpander.IsExpanded = false;
        status.Text = NativeIdentityRestriction.Label;
        queryFeedback.Begin(requestVersion, false);
        RenderQueryFeedback();
        if (unrestrictedIdentityContent is null)
        {
            CloseIdentityFlyouts(this);
            unrestrictedIdentityContent = Content;
            var notice = new TextBlock { Text = NativeIdentityRestriction.Label,
                FontSize = 18, Foreground = Secondary, TextWrapping = TextWrapping.Wrap };
            AutomationProperties.SetAutomationId(notice, "DailyResearchIdentityRestriction");
            AutomationProperties.SetName(notice, NativeIdentityRestriction.Label);
            Content = notice;
        }
    }

    // Restoration itself performs no query. MainPage next calls the unchanged
    // foreground LoadIndex, which resets defaults and publishes only its version.
    public void RestoreIdentityContent()
    {
        if (unrestrictedIdentityContent is null) return;
        Content = unrestrictedIdentityContent;
        unrestrictedIdentityContent = null;
        if (IsLoaded) localRefreshTimer?.Start();
    }

    private static void CloseIdentityFlyouts(DependencyObject node)
    {
        if (node is Button button) button.Flyout?.Hide();
        if (node is AppBarButton command) command.Flyout?.Hide();
        for (var i = 0; i < VisualTreeHelper.GetChildrenCount(node); i++)
            CloseIdentityFlyouts(VisualTreeHelper.GetChild(node, i));
    }
}
