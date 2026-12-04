namespace GuanlanDesktop.Services;

// Owned by the UI thread. A late completion may not restore an unloaded page.
internal sealed class LatestLoadGate
{
    private long revision;
    public bool IsLoading { get; private set; }
    public long Begin() { IsLoading = true; return ++revision; }
    public bool IsCurrent(long ticket) => ticket == revision && IsLoading;
    public bool Complete(long ticket)
    {
        if (!IsCurrent(ticket)) return false;
        IsLoading = false;
        return true;
    }
    public void Invalidate() { revision++; IsLoading = false; }
}
