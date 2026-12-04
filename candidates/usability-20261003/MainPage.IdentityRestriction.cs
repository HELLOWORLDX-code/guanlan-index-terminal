using GuanlanDesktop.Models;
using GuanlanDesktop.Services;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;

namespace GuanlanDesktop;

public sealed partial class MainPage
{
    private readonly Dictionary<UIElement, Visibility> identityHiddenSurfaces = new();

    private void RestoreIdentitySurfaces()
    {
        foreach (var pair in identityHiddenSurfaces) pair.Key.Visibility = pair.Value;
        identityHiddenSurfaces.Clear();
        DailyResearch.RestoreIdentityContent();
    }

    private void ShowIdentityRestrictedEntry(LocalCatalogEntry entry)
    {
        // Invalidate the asynchronous reader before changing the visible identity.
        ClearIdentityRestrictedHistory();
        _selectedCanonicalId = entry.CanonicalId;
        _queriedHistoryCoverage.Remove(entry.CanonicalId);
        FullDetailFactsheet.ShowIndex(null); // Cancels its generation and refresh callback; null does no disk read.
        void Hide(UIElement element)
        {
            if (!identityHiddenSurfaces.ContainsKey(element)) identityHiddenSurfaces[element] = element.Visibility;
            element.Visibility = Visibility.Collapsed;
        }
        foreach (var child in FullIndexDetailContent.Children)
            if (child != DetailHeaderLayout && child != DailyResearch) Hide(child);
        foreach (var tab in IndexResearchTabs.TabItems.OfType<TabViewItem>().Skip(1)) Hide(tab);
        IndexResearchTabs.SelectedIndex = 0;
        WorkspaceTitle.Text = "指数研究";
        WorkspaceDescription.Text = NativeIdentityRestriction.Label;
        ResearchModelStatus.Text = NativeIdentityRestriction.Label;
        SelectedIndexTitle.Text = NativeIdentityRestriction.DisplayName(entry);
        SelectedIndexIdentity.Text = $"{entry.CanonicalId} · {NativeIdentityRestriction.Label}";
        SelectedIndexIdentityStage.Text = SelectedIndexMonitoringStatus.Text = SelectedIndexMonitoringStage.Text = NativeIdentityRestriction.Label;
        SelectedIndexMonitoringMarket.Text = SelectedIndexMetricCoverageStatus.Text = NativeIdentityRestriction.Label;
        SelectedIndexMarketChange.Text = SelectedIndexMarketDate.Text = "";
        SelectedIndexDataDate.Text = NativeIdentityRestriction.Label;
        SelectedIndexHistoricalValuationFieldRows.ItemsSource = null;
        FullDetailHistoricalValuationFieldRows.ItemsSource = null;
        SelectedIndexEvidenceMatrixRows.ItemsSource = null;
        SelectedIndexResearchEvidenceMatrixRows.ItemsSource = null;
        ShowIdentityRestrictedBrief(entry);
        UpdateWatchlistControls();
        IndexResearchDetailPanel.Visibility = Visibility.Visible;
    }

    private void ShowIdentityRestrictedBrief(LocalCatalogEntry entry)
    {
        LocalResearchBriefTitle.Text = $"{NativeIdentityRestriction.DisplayName(entry)} · {NativeIdentityRestriction.Label}";
        LocalResearchBrief.Text = LocalResearchAnswer.Text = NativeIdentityRestriction.Label;
    }

    private void ClearIdentityRestrictedHistory()
    {
        DailyResearch.ShowIdentityRestriction();
        FullDetailMarket.Text = FullDetailMarketDate.Text = "";
        DailyResearch.SetQuoteHeader("", null);
        _activeHistoricalSeries = null;
        _historyViewStartIndex = _fullHistoryViewStartIndex = 0;
        _historyViewEndIndex = _fullHistoryViewEndIndex = -1;
        _historyCrosshairLine = null;
        _historyCrosshairPoint = null;
        _historyHoverLabel = null;
        _fullHistoryCrosshairLine = null;
        _fullHistoryCrosshairPoint = null;
        _fullHistoryHoverLabel = null;
        HistoryPlotCanvas.Children.Clear(); OverviewHistoryPlotCanvas.Children.Clear(); FullDetailHistoryPlotCanvas.Children.Clear();
        HistoryPlotReadout.Text = FullDetailHistoryReadout.Text = NativeIdentityRestriction.Label;
        HistoricalLatestPoint.Text = OverviewHistoricalLatestPoint.Text = "";
        HistoricalPointsStatus.Text = HistoricalPointsRange.Text = OverviewHistoricalStatus.Text = OverviewHistoricalRange.Text = NativeIdentityRestriction.Label;
        HistoryPlotSurface.Visibility = OverviewHistorySurface.Visibility = Visibility.Collapsed;
    }
}
