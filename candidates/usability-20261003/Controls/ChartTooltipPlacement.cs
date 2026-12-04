namespace GuanlanDesktop.Controls;

/// <summary>Pure layout shared by hover and tap. Never moves the chart itself.</summary>
internal static class ChartTooltipPlacement
{
    internal static double Width(double canvasWidth, bool detailed = false)
        => Math.Min(detailed ? 520 : 340, Math.Max(1, Finite(canvasWidth) - 16));

    internal static double Height(double canvasHeight) => Math.Max(0, Finite(canvasHeight) - 16);

    // Keep each two-line financial readout legible; reflow instead of squeezing.
    internal static int BandColumns(double surfaceWidth)
        => Finite(surfaceWidth) >= 460 ? 3 : Finite(surfaceWidth) >= 300 ? 2 : 1;

    internal static (double Left, double Top) Place(double canvasWidth, double canvasHeight,
        double anchorX, double width, double height)
    {
        canvasWidth = Finite(canvasWidth); canvasHeight = Finite(canvasHeight);
        width = Math.Max(0, Finite(width)); height = Math.Max(0, Finite(height));
        double edge = Math.Min(8, canvasWidth / 2);
        double rightLimit = Math.Max(edge, canvasWidth - width - edge);
        anchorX = Math.Clamp(Finite(anchorX), 0, canvasWidth);
        // Prefer the right, but switch sides before clamping. Otherwise the
        // tooltip covers the inspected date whenever the pointer nears the end.
        double x = anchorX + 14;
        if (x > rightLimit) x = anchorX - width - 14;
        double yEdge = Math.Min(8, canvasHeight / 2);
        double top = Math.Clamp(24, yEdge, Math.Max(yEdge, canvasHeight - height - yEdge));
        return (Math.Clamp(x, edge, rightLimit), top);
    }

    private static double Finite(double value) => double.IsFinite(value) ? Math.Max(0, value) : 0;
}
