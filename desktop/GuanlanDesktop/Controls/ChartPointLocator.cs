namespace GuanlanDesktop.Controls;

/// <summary>Maps a pointer or tap to one existing row; never creates a calendar point.</summary>
internal static class ChartPointLocator
{
    internal static int Nearest(double pointerX, int left, int right, Func<int, double> position)
    {
        if (!double.IsFinite(pointerX) || left < 0 || right < left || position is null)
            throw new ArgumentException("chart_point_locator_invalid");
        double first = position(left), last = position(right);
        if (!double.IsFinite(first) || !double.IsFinite(last) || (right > left && first >= last))
            throw new ArgumentException("chart_point_axis_invalid");
        if (pointerX <= first) return left;
        if (pointerX >= last) return right;
        int lo = left, hi = right;
        while (lo < hi)
        {
            int mid = lo + (hi - lo) / 2;
            double at = position(mid);
            if (!double.IsFinite(at)) throw new ArgumentException("chart_point_axis_invalid");
            if (at < pointerX) lo = mid + 1; else hi = mid;
        }
        double current = position(lo), previous = position(lo - 1);
        if (!double.IsFinite(previous) || previous >= current)
            throw new ArgumentException("chart_point_axis_invalid");
        // Equal distance selects the later trading day consistently for hover and tap.
        return pointerX - previous < current - pointerX ? lo - 1 : lo;
    }
}
