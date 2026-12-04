using System.Globalization;
using System.Text.Json;

namespace GuanlanDesktop.Controls;

/// <summary>One immutable date axis per accepted response; no sampling or interpolation.</summary>
internal sealed class ChartDateCache
{
    private readonly DateOnly[] dates;
    internal ChartDateCache(IEnumerable<JsonElement> rows)
    {
        dates = rows.Select(row => DateOnly.ParseExact(row.GetProperty("tradeDate").GetString()!,
            "yyyy-MM-dd", CultureInfo.InvariantCulture)).ToArray();
        for (int i = 1; i < dates.Length; i++)
            if (dates[i] <= dates[i - 1]) throw new InvalidDataException("daily_dates_invalid");
    }
    internal DateOnly this[int index] => dates[index];
    internal double Fraction(int index, int left, int right)
        => (double)(dates[index].DayNumber - dates[left].DayNumber)
            / Math.Max(1, dates[right].DayNumber - dates[left].DayNumber);
}
