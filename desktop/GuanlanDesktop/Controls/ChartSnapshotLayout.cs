namespace GuanlanDesktop.Controls;

/// <summary>Semantic fields for the summary strip; unavailable valuation is not a price statistic.</summary>
public static class ChartSnapshotLayout
{
    // Stable cell identities: date, price, metric, percentile, valuation state,
    // composite percentile.  Do not reserve an empty composite column.
    public static int[] VisibleCells(bool priceMetric, bool valuation, bool compositeAvailable, bool percentileAvailable = true) => (priceMetric, valuation && percentileAvailable, compositeAvailable) switch
    {
        (true, false, _) => [0, 1],
        (false, false, _) => [0, 1, 2],
        (true, true, _) => [0, 1, 3, 4],
        (false, true, true) => [0, 1, 2, 3, 5, 4],
        _ => [0, 1, 2, 3, 4]
    };
}
