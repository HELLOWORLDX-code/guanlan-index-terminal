namespace GuanlanDesktop.Controls;

/// <summary>Shared column policy; rows grow with text instead of clipping at a fixed height.</summary>
public static class MetricStripLayout
{
    public static int Columns(double width, int itemCount)
    {
        if (itemCount <= 0) return 0;
        if (!double.IsFinite(width) || width <= 0) return 1;
        return Math.Min(itemCount, Math.Clamp((int)Math.Min(6, (width + 24) / 214), 1, 6));
    }
}
