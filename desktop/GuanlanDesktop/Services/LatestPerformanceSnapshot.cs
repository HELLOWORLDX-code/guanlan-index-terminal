using System.Text.Json;

namespace GuanlanDesktop.Services;

internal sealed record LatestPerformanceItem(string Key, string Label, string ComparisonDate,
    double ComparisonClose, double ReturnPercent);
internal sealed record LatestYearRange(string StartDate, string LowDate, double LowClose,
    string HighDate, double HighClose, double? PositionPercent, double RiseFromLowPercent,
    double DrawdownFromHighPercent);

internal static class LatestPerformanceSnapshot
{
    internal static IReadOnlyList<LatestPerformanceItem> Read(JsonElement response, string latestDate)
    {
        if (!response.TryGetProperty("latestPerformance", out var performance)
            || performance.ValueKind != JsonValueKind.Object
            || !performance.TryGetProperty("tradeDate", out var day)
            || day.ValueKind != JsonValueKind.String || day.GetString() != latestDate)
            return [];
        var result = new List<LatestPerformanceItem>();
        foreach (var (key, label) in new[] { ("previousTradingDay", "当日"), ("oneMonth", "近1月"),
            ("threeMonths", "近3月"), ("yearToDate", "今年以来"), ("oneYear", "近1年") })
        {
            if (!performance.TryGetProperty(key, out var item) || item.ValueKind != JsonValueKind.Object
                || !item.TryGetProperty("comparisonDate", out var date) || date.ValueKind != JsonValueKind.String
                || !DateOnly.TryParseExact(date.GetString(), "yyyy-MM-dd", out var compared)
                || !DateOnly.TryParseExact(latestDate, "yyyy-MM-dd", out var latest) || compared >= latest
                || !item.TryGetProperty("comparisonClose", out var close) || close.ValueKind != JsonValueKind.Number
                || !close.TryGetDouble(out var comparisonClose) || !double.IsFinite(comparisonClose) || comparisonClose <= 0
                || !item.TryGetProperty("returnPercent", out var value) || value.ValueKind != JsonValueKind.Number
                || !value.TryGetDouble(out var percent) || !double.IsFinite(percent)) continue;
            result.Add(new(key, label, date.GetString()!, comparisonClose, percent));
        }
        return result;
    }

    internal static LatestYearRange? ReadYearRange(JsonElement response, string latestDate)
    {
        if (!response.TryGetProperty("latestPerformance", out var performance)
            || performance.ValueKind != JsonValueKind.Object
            || !performance.TryGetProperty("tradeDate", out var day) || day.GetString() != latestDate
            || !performance.TryGetProperty("oneYearRange", out var range) || range.ValueKind != JsonValueKind.Object)
            return null;
        static string? Day(JsonElement item, string key) => item.TryGetProperty(key, out var value)
            && value.ValueKind == JsonValueKind.String && DateOnly.TryParseExact(value.GetString(), "yyyy-MM-dd", out _)
            ? value.GetString() : null;
        static double? Number(JsonElement item, string key) => item.TryGetProperty(key, out var value)
            && value.ValueKind == JsonValueKind.Number && value.TryGetDouble(out var number) && double.IsFinite(number)
            ? number : null;
        var start = Day(range, "startDate"); var lowDay = Day(range, "lowDate"); var highDay = Day(range, "highDate");
        var low = Number(range, "lowClose"); var high = Number(range, "highClose"); var position = Number(range, "positionPercent");
        var rise = Number(range, "riseFromLowPercent"); var drawdown = Number(range, "drawdownFromHighPercent");
        if (start is null || lowDay is null || highDay is null || low is null || high is null || low <= 0 || high < low
            || string.CompareOrdinal(start, lowDay) > 0 || string.CompareOrdinal(start, highDay) > 0
            || string.CompareOrdinal(lowDay, latestDate) > 0 || string.CompareOrdinal(highDay, latestDate) > 0
            || position is not null && (position < 0 || position > 100)
            || rise is null || rise < 0 || drawdown is null || drawdown > 0) return null;
        return new(start, lowDay, low.Value, highDay, high.Value, position, rise.Value, drawdown.Value);
    }
}
