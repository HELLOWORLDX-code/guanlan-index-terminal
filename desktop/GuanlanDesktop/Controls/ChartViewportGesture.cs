namespace GuanlanDesktop.Controls;

/// <summary>Both mouse and touch must stop when their initial coordinate space expires.</summary>
internal readonly record struct ChartGestureContext(int RequestVersion, bool NaturalAxis, double PlotWidth)
{
    internal bool Matches(int version, bool naturalAxis, double width) =>
        RequestVersion == version && NaturalAxis == naturalAxis
        && double.IsFinite(PlotWidth) && PlotWidth > 0
        && double.IsFinite(width) && width > 0 && PlotWidth == width;
}

/// <summary>
/// A gesture transforms the initial viewport, never the previous rounded frame.
/// Axis positions are trading-day indices or calendar-day numbers. No data rows
/// are removed, interpolated, or reordered when the viewport changes.
/// </summary>
internal sealed class ChartViewportGesture
{
    private readonly double[] axis;
    private readonly int initialLeft, initialRight;
    private readonly double width, ratio, anchor, span;

    internal ChartViewportGesture(double[] positions, int left, int right, double plotWidth, double anchorRatio)
    {
        if (positions.Length == 0 || left < 0 || right < left || right >= positions.Length
            || !double.IsFinite(plotWidth) || plotWidth <= 0 || !double.IsFinite(anchorRatio))
            throw new ArgumentException("Invalid gesture viewport");
        for (int i = 0; i < positions.Length; i++)
            if (!double.IsFinite(positions[i]) || i > 0 && positions[i] <= positions[i - 1])
                throw new ArgumentException("Axis must be finite and strictly increasing");
        axis = (double[])positions.Clone();
        initialLeft = left; initialRight = right; width = plotWidth;
        ratio = Math.Clamp(anchorRatio, 0, 1);
        span = axis[right] - axis[left];
        anchor = axis[left] + ratio * span;
    }

    internal (int Left, int Right) Resolve(double cumulativeScale, double cumulativeTranslationX, int minimumRows = 2)
    {
        if (!double.IsFinite(cumulativeScale) || cumulativeScale <= 0
            || !double.IsFinite(cumulativeTranslationX) || axis.Length < 2)
            return (initialLeft, initialRight);
        // Date selection and the range navigator may intentionally select one day.
        // Keep that selection at rest, but let zoom-out recover a multi-day view.
        // Use real neighbouring axis spacing, never fabricate a trading date.
        double effectiveSpan = span;
        if (span == 0)
        {
            if (cumulativeScale >= 1) return (initialLeft, initialRight);
            double before = initialLeft > 0 ? axis[initialLeft] - axis[initialLeft - 1] : double.PositiveInfinity;
            double after = initialRight < axis.Length - 1 ? axis[initialRight + 1] - axis[initialRight] : double.PositiveInfinity;
            effectiveSpan = Math.Min(before, after);
        }
        double fullSpan = axis[^1] - axis[0];
        double nextSpan = Math.Min(fullSpan, effectiveSpan / cumulativeScale);
        // Translation is measured in the newly scaled axis, so the date under
        // the fingers stays under them during simultaneous pinch and pan.
        double start = anchor - (ratio + cumulativeTranslationX / width) * nextSpan;
        start = Math.Clamp(start, axis[0], axis[^1] - nextSpan);
        int left = Nearest(start), right = Nearest(start + nextSpan);
        int minimum = Math.Clamp(minimumRows, 2, axis.Length);
        if (right - left + 1 < minimum)
        {
            // Keep the nearest real date at the pointer's relative position.
            // This is a viewport limit, not interpolation of missing dates.
            int anchorIndex = Nearest(start + ratio * nextSpan);
            left = Math.Clamp(anchorIndex - (int)Math.Round(ratio * (minimum - 1)), 0, axis.Length - minimum);
            right = left + minimum - 1;
        }
        return (left, right);
    }

    private int Nearest(double value)
    {
        int lo = 0, hi = axis.Length - 1;
        while (lo < hi)
        {
            int mid = (lo + hi) / 2;
            if (axis[mid] < value) lo = mid + 1; else hi = mid;
        }
        return lo > 0 && value - axis[lo - 1] < axis[lo] - value ? lo - 1 : lo;
    }
}
