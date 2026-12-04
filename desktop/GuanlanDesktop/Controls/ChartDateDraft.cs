namespace GuanlanDesktop.Controls;

/// <summary>
/// Keeps unsubmitted date edits separate from dates supplied by chart loading.
/// A background data refresh may advance clean dates, but must not consume a
/// draft. Explicit queries/navigation intentionally replace the old draft.
/// </summary>
public sealed class ChartDateDraft
{
    private (DateTimeOffset Start, DateTimeOffset End)? baseline;

    public bool Preserve(bool background, DateTimeOffset start, DateTimeOffset end) =>
        background && baseline is { } value && (start != value.Start || end != value.End);

    public void Accept(DateTimeOffset start, DateTimeOffset end) => baseline = (start, end);
}
