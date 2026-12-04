using System.Globalization;
using System.Text.Json;

namespace GuanlanDesktop.Controls;

/// <summary>
/// Immutable facts for exactly one hovered daily row.  Nothing in this reader
/// falls back to the response's latest observation or another metric.
/// </summary>
internal sealed record ChartTooltipFacts(
    string TradeDate,
    string MetricKey,
    double? ClosePrice,
    double? MetricValue,
    double? MetricRawValue,
    double? Percentile,
    double? CompositePercentile,
    double? StatePercentile,
    string ValuationDetailLevel,
    string UpdatedAt,
    string DataStatus,
    string MissingReason)
{
    internal static ChartTooltipFacts Read(JsonElement row, string metricKey)
    {
        if (row.ValueKind != JsonValueKind.Object || string.IsNullOrWhiteSpace(metricKey))
            throw new InvalidDataException("tooltip_daily_row_invalid");
        string day = Text(row, "tradeDate");
        if (!DateOnly.TryParseExact(day, "yyyy-MM-dd", CultureInfo.InvariantCulture,
                DateTimeStyles.None, out _))
            throw new InvalidDataException("tooltip_trade_date_invalid");
        string reason = "";
        if (row.TryGetProperty("missingReason", out var reasons)
            && reasons.ValueKind == JsonValueKind.Object
            && reasons.TryGetProperty(metricKey, out var value)
            && value.ValueKind == JsonValueKind.String)
            reason = value.GetString() ?? "";
        return new(day, metricKey, Number(row, "closePrice"), Number(row, "metricValue"),
            Number(row, "metricRawValue"), Number(row, "percentile"),
            Number(row, "compositePercentile"), Number(row, "statePercentile"),
            Text(row, "valuationDetailLevel"), Text(row, "updatedAt"),
            Text(row, "dataStatus"), reason);
    }

    private static string Text(JsonElement row, string key)
        => row.TryGetProperty(key, out var value) && value.ValueKind == JsonValueKind.String
            ? value.GetString() ?? "" : "";

    private static double? Number(JsonElement row, string key)
    {
        if (!row.TryGetProperty(key, out var value) || value.ValueKind != JsonValueKind.Number
            || !value.TryGetDouble(out double number) || !double.IsFinite(number)) return null;
        return number;
    }
}
