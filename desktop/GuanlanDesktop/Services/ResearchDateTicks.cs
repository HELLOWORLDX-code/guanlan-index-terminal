namespace GuanlanDesktop.Services;

/// <summary>Calendar-aware labels for actual observations, never synthetic rows.
/// Tick thinning affects labels only; prices and hover retain daily resolution.</summary>
public static class ResearchDateTicks
{
    public sealed record Tick(int Index, string Label, double Left);

    public static IReadOnlyList<Tick> Build(IReadOnlyList<DateOnly> dates, IReadOnlyList<double> positions)
    {
        if (dates.Count != positions.Count) throw new ArgumentException("Tick positions must match dates.");
        if (dates.Count == 0) return [];
        for (int i = 0; i < dates.Count; i++)
            if (!double.IsFinite(positions[i]) || i > 0 && (dates[i] <= dates[i-1] || positions[i] < positions[i-1]))
                throw new ArgumentException("Date ticks require sorted observations and finite positions.");
        int span = dates[^1].DayNumber - dates[0].DayNumber;
        string format = span > 1096 ? "yyyy" : span > 92 ? "yyyy-MM" : "yyyy-MM-dd";
        double width = format.Length * 7.0;
        double minimum = positions[0], maximum = positions[^1];
        var result = new List<Tick>();
        string previousBucket = "";
        for (int i = 0; i < dates.Count; i++)
        {
            string label = dates[i].ToString(format, System.Globalization.CultureInfo.InvariantCulture);
            bool candidate = label != previousBucket;
            previousBucket = label;
            if (!candidate || result.Any(t => t.Label == label)) continue;
            double x = Math.Clamp(positions[i] - width / 2, minimum, Math.Max(minimum, maximum - width));
            if (result.Count > 0 && x < result[^1].Left + width + 12) continue;
            result.Add(new Tick(i, label, x));
        }
        return result;
    }
}
