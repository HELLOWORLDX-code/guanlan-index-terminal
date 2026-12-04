namespace GuanlanDesktop.Controls;

public enum ChartQueryFeedbackKind
{
    None,
    ReadFailed,
    RefreshFailed,
    InvalidDateRange
}

/// <summary>Fixed public copy only; no provider text or financial state.</summary>
public sealed class ChartQueryFeedback
{
    private int activeRequest;
    private ChartQueryFeedbackKind readFailure;
    private bool invalidDates;
    public ChartQueryFeedbackKind Kind => invalidDates ? ChartQueryFeedbackKind.InvalidDateRange : readFailure;
    public string Text => Kind switch
    {
        ChartQueryFeedbackKind.None => "",
        ChartQueryFeedbackKind.ReadFailed => "日频读取暂不可用，请重试。",
        ChartQueryFeedbackKind.RefreshFailed => "刷新暂不可用，保留上次数据及原日期。",
        ChartQueryFeedbackKind.InvalidDateRange => "开始日期不能晚于结束日期，请调整后重试。",
        _ => "日频读取暂不可用，请重试。"
    };

    public void Begin(int requestVersion, bool backgroundRefresh)
    {
        activeRequest = requestVersion;
        // A new explicit request owns its own feedback (possibly a new index).
        // Background retry does not hide a retained-data warning while pending.
        if (!backgroundRefresh)
        {
            invalidDates = false;
            readFailure = ChartQueryFeedbackKind.None;
        }
    }

    public void InvalidDates() => invalidDates = true;

    public void AcceptDates()
    {
        invalidDates = false;
    }

    public void Complete(int requestVersion, bool success, bool backgroundRefresh, bool hasRetainedRows)
    {
        // An old/cancelled request cannot replace the current request's notice.
        // Record the read result even while a newer date-edit warning has
        // display priority. Correcting dates must not erase an unresolved read.
        if (requestVersion != activeRequest) return;
        readFailure = success ? ChartQueryFeedbackKind.None
            : backgroundRefresh && hasRetainedRows ? ChartQueryFeedbackKind.RefreshFailed
            : ChartQueryFeedbackKind.ReadFailed;
    }
}
