using System.Globalization;
using System.Text.Json;

namespace GuanlanDesktop.Controls;

/// <summary>Original-row boundaries separated by confirmed missing trading dates.
/// Does not add points, infer weekend gaps, or change any financial values.</summary>
public static class ChartCalendarBreaks
{
    public static HashSet<int> Build(JsonElement response, IReadOnlyList<JsonElement> rows)
    {
        var result = new HashSet<int>();
        if (!response.TryGetProperty("dataCompleteness", out var coverage)
            || coverage.ValueKind != JsonValueKind.Object
            || !coverage.TryGetProperty("calendarStatus", out var status)
            || status.ValueKind != JsonValueKind.String || status.GetString() != "normal") return result;
        if (!coverage.TryGetProperty("historicalMissingDates", out var missing) || missing.ValueKind != JsonValueKind.Array)
            throw new InvalidDataException("calendar_historical_missing_dates_invalid");
        static DateOnly Parse(JsonElement value) => value.ValueKind == JsonValueKind.String
            && DateOnly.TryParseExact(value.GetString(), "yyyy-MM-dd", CultureInfo.InvariantCulture,
                DateTimeStyles.None, out var day) ? day : throw new InvalidDataException("calendar_date_invalid");
        var gaps = missing.EnumerateArray().Select(Parse).Distinct().Order().ToArray();
        if (gaps.Length == 0 || rows.Count < 2) return result;
        int cursor = 0;
        var previous = Parse(rows[0].GetProperty("tradeDate"));
        for (int i = 1; i < rows.Count; i++)
        {
            var current = Parse(rows[i].GetProperty("tradeDate"));
            while (cursor < gaps.Length && gaps[cursor] <= previous) cursor++;
            if (cursor < gaps.Length && gaps[cursor] < current) result.Add(i);
            previous = current;
        }
        return result;
    }
}
