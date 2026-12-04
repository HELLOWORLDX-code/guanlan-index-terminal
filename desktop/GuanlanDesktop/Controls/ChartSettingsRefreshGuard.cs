namespace GuanlanDesktop.Controls;

/// <summary>
/// Defers automatic chart publication while its settings are being edited.
/// An open/close cycle also invalidates a response already in flight, so that
/// a late response cannot overwrite the date selection from that interaction.
/// UI-thread owned; explicit user queries are not blocked by this guard.
/// </summary>
public sealed class ChartSettingsRefreshGuard
{
    public bool IsOpen { get; private set; }
    public long Revision { get; private set; }
    public void Open() { IsOpen = true; Revision++; }
    public void Close() { IsOpen = false; Revision++; }
    // Both the chart timer and the page's monitoring timer must use this gate.
    // An automatic read must not cancel an explicit range/metric request.
    public bool CanStartBackgroundRefresh(bool isLoaded, bool queryInProgress, bool gestureActive) =>
        isLoaded && !queryInProgress && !gestureActive && !IsOpen;
    public bool CanPublish(long requestRevision) => !IsOpen && Revision == requestRevision;
}
