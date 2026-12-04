namespace GuanlanDesktop.Controls;

/// <summary>A coloured edge run. Endpoints refer to original daily rows.</summary>
public readonly record struct ChartStateRun(int Start, int End, string Level);

public static class ChartStateRuns
{
    /// <summary>Real observations with no drawable adjacent edge in this viewport.
    /// Calendar gaps and missing values both break adjacency; no value is invented.</summary>
    public static IReadOnlyList<int> IsolatedPoints(int first, int last,
        Func<int, bool> valid, Func<int, bool>? breakBefore = null)
    {
        var result = new List<int>();
        if (first < 0 || last < first) return result;
        for (int i = first; i <= last; i++)
        {
            if (!valid(i)) continue;
            bool before = i > first && valid(i - 1) && breakBefore?.Invoke(i) != true;
            bool after = i < last && valid(i + 1) && breakBefore?.Invoke(i + 1) != true;
            if (!before && !after) result.Add(i);
        }
        return result;
    }

    /// <summary>
    /// Combine neighbouring edges only when their destination-day states agree.
    /// Invalid points break the geometry. No row, edge or state is interpolated.
    /// </summary>
    public static IReadOnlyList<ChartStateRun> Build(int first, int last,
        Func<int, bool> valid, Func<int, string> level, Func<int, bool>? breakBefore = null)
    {
        var result = new List<ChartStateRun>();
        if (first < 0 || last < first) return result;
        ChartStateRun? current = null;
        bool previousValid = valid(first);
        for (int i = first + 1; i <= last; i++)
        {
            bool currentValid = valid(i);
            if (!previousValid || !currentValid || breakBefore?.Invoke(i) == true)
            {
                if (current is {} completed) result.Add(completed);
                current = null;
            }
            else
            {
                string state = level(i);
                if (current is {} run && run.End == i - 1 && run.Level == state)
                    current = run with { End = i };
                else
                {
                    if (current is {} completed) result.Add(completed);
                    current = new ChartStateRun(i - 1, i, state);
                }
            }
            previousValid = currentValid;
        }
        if (current is {} final) result.Add(final);
        return result;
    }
}
