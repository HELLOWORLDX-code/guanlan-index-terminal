namespace GuanlanDesktop.Controls;

/// <summary>Fixed-domain range gestures. Delta is cumulative from drag start.</summary>
internal static class ChartRangeSelection
{
    internal static (int Left, int Right) Normalize(int count, int left, int right)
    {
        if (count < 1) return (0, 0);
        left = Math.Clamp(left, 0, count - 1);
        right = Math.Clamp(right, left, count - 1);
        return (left, right);
    }

    internal static (int Left, int Right) Navigate(int count, int left, int right,
        int edge, string command)
    {
        if (count < 2) return (0, 0);
        (left, right) = Normalize(count, left, right);
        int page = Math.Max(1, right - left);
        int delta = command switch
        {
            "previous" => -1,
            "next" => 1,
            "pagePrevious" => -page,
            "pageNext" => page,
            "first" => -(count - 1),
            "last" => count - 1,
            _ => 0
        };
        return Resolve(count, left, right, delta, count - 1, edge);
    }

    internal static (int Left, int Right) Resolve(int count, int left, int right,
        double pixelDelta, double trackWidth, int edge)
    {
        if (count < 2) return (0, 0);
        (left, right) = Normalize(count, left, right);
        if (!double.IsFinite(pixelDelta) || !double.IsFinite(trackWidth) || trackWidth <= 0)
            return (left, right);
        // Bound before casting, including pointers dragged far outside the window.
        int delta = (int)Math.Round(Math.Clamp(pixelDelta / trackWidth, -1, 1) * (count - 1));
        if (edge < 0) return (Math.Clamp(left + delta, 0, right), right);
        if (edge > 0) return (left, Math.Clamp(right + delta, left, count - 1));
        int width = right - left;
        int nextLeft = Math.Clamp(left + delta, 0, count - 1 - width);
        return (nextLeft, nextLeft + width);
    }
}
