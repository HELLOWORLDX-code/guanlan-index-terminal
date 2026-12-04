using System.Globalization;
using System.Text.Json;

namespace GuanlanDesktop.Services;

/// <summary>Display a separately dated published metric; never forward-fill chart rows.</summary>
public sealed record RecentMetricPresentation(double Value, string Date, LatestMetricRank? Rank)
{
    public static RecentMetricPresentation? Read(JsonElement response, string field, string key, DateOnly today)
    {
        if (response.ValueKind != JsonValueKind.Object
            || !response.TryGetProperty("latestObservation", out var observed)
            || observed.ValueKind != JsonValueKind.Object
            || !Day(observed, out var marketDay) || marketDay > today) return null;
        string date = marketDay.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture);
        if (observed.TryGetProperty(field, out var actual) && actual.ValueKind != JsonValueKind.Null)
        {
            // An invalid current multiple is not permission to substitute an old good one.
            if (actual.ValueKind != JsonValueKind.Number || !actual.TryGetDouble(out var value)
                || !double.IsFinite(value) || value <= 0) return null;
            return new(value, date, LatestMetricRank.Read(response, date, key, value));
        }
        if (key is "close" or "earnings_yield") return null;
        if (response.TryGetProperty("latestResearch", out var latest)
            && latest.ValueKind == JsonValueKind.Object
            && latest.TryGetProperty("rawValues", out var raw) && raw.ValueKind == JsonValueKind.Object
            && raw.TryGetProperty(key, out var invalid) && invalid.ValueKind != JsonValueKind.Null) return null;
        if (!response.TryGetProperty("latestMetricResearch", out var references)
            || references.ValueKind != JsonValueKind.Object
            || !references.TryGetProperty(key, out var reference) || reference.ValueKind != JsonValueKind.Object
            || !Day(reference, out var metricDay) || metricDay >= marketDay
            || !reference.TryGetProperty("values", out var values) || values.ValueKind != JsonValueKind.Object
            || !values.TryGetProperty(key, out var number) || number.ValueKind != JsonValueKind.Number
            || !number.TryGetDouble(out var previous) || !double.IsFinite(previous) || previous <= 0) return null;
        date = metricDay.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture);
        // Reuse the existing rank validation on this exact dated reference.
        LatestMetricRank? rank = null;
        if (response.TryGetProperty("thresholdConfig", out var thresholds) && thresholds.ValueKind == JsonValueKind.Object)
        {
            var datedResponse = JsonSerializer.SerializeToElement(new { latestResearch = reference, thresholdConfig = thresholds });
            rank = LatestMetricRank.Read(datedResponse, date, key, previous);
        }
        return new(previous, date, rank);
    }

    private static bool Day(JsonElement value, out DateOnly day)
    {
        day = default;
        return value.TryGetProperty("tradeDate", out var property) && property.ValueKind == JsonValueKind.String
            && DateOnly.TryParseExact(property.GetString(), "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out day);
    }
}
