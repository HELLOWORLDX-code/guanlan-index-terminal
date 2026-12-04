namespace GuanlanDesktop.Models;

/// <summary>
/// A verified, deliberately restricted historical point series. It contains no source prose,
/// valuation value, percentile, recommendation, or model result.
/// </summary>
public sealed record LocalHistoricalPriceSnapshot(
    bool IsVerified,
    string StatusText,
    IReadOnlyDictionary<string, LocalHistoricalPriceSeries> Series)
{
    public static LocalHistoricalPriceSnapshot Restricted() => new(
        false,
        "历史点位未通过本地完整性校验；不显示图线或价格。",
        new Dictionary<string, LocalHistoricalPriceSeries>(StringComparer.Ordinal));

    public static LocalHistoricalPriceSnapshot Verified(IReadOnlyDictionary<string, LocalHistoricalPriceSeries> series) => new(
        true,
        "历史点位已验证为本地基础数据；来源与口径审计尚未完成。",
        series);
}

public sealed record LocalHistoricalPriceSeries(
    string CanonicalId,
    string StartDate,
    string EndDate,
    IReadOnlyList<LocalHistoricalPricePoint> Points,
    int RetainedPointCount);

public sealed record LocalHistoricalPricePoint(string Date, double Close);
