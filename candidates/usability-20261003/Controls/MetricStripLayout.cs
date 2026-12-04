namespace GuanlanDesktop.Controls;

/// <summary>Shared column policy; rows grow with text instead of clipping at a fixed height.</summary>
public static class MetricStripLayout
{
    // Latest values use shorter labels than the chart's detailed snapshot.
    // Keep both policies separate so zoom/readout layouts are unchanged.
    public static int CompactColumns(double width, int itemCount)
    {
        if (itemCount <= 0) return 0;
        if (!double.IsFinite(width) || width <= 0) return 1;
        return Math.Min(itemCount, Math.Clamp((int)Math.Min(4, (width + 16) / 176), 1, 4));
    }

    public static bool SupplementBeside(double width, int dailyCount, int monthlyCount) =>
        double.IsFinite(width) && width >= 880 && dailyCount > 0 && monthlyCount > 0;

    public static int Columns(double width, int itemCount)
    {
        if (itemCount <= 0) return 0;
        if (!double.IsFinite(width) || width <= 0) return 1;
        return Math.Min(itemCount, Math.Clamp((int)Math.Min(6, (width + 24) / 214), 1, 6));
    }
}
