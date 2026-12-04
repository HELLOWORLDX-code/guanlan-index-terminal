using System.Globalization;
using System.Text.Json;

namespace GuanlanDesktop.Controls;

/// <summary>Exports original daily response rows, never rendered geometry or sampled points.</summary>
internal static class DailyChartExport
{
    private static readonly string[] RowFields = ["tradeDate", "closePrice", "peSource", "peTtm", "peLyr", "pb", "psTtm",
        "dividendYield", "metricValue", "metricRawValue", "percentile", "compositePercentile", "stateMetric",
        "peSourcePercentile", "pePercentile", "peLyrPercentile", "pbPercentile", "psPercentile",
        "dividendYieldExpensivePercentile", "earningsYieldExpensivePercentile",
        "statePercentile", "valuationLevel", "valuationDetailLevel", "distanceToNextBoundary", "weightCoverage",
        "dataSource", "sourceDate", "updatedAt", "dataStatus", "missingReason", "calculationReason",
        "effectiveWeights", "sampleCounts"];
    private static readonly string[] ContextFields = ["indexCode", "indexName", "metric", "chartMode", "percentilePeriod",
        "calculationMode", "sampleScope", "referenceStartDate", "startDate", "endDate", "configDigest", "calculatedAt"];
    private static readonly string[] Metrics = ["pe_source", "pe_ttm", "pe_lyr", "pb", "ps_ttm", "dividend_yield"];
    private static readonly string[] Quantiles = ["q10", "q30", "q50", "q70", "q90"];

    internal static JsonElement Field(JsonElement element, string key) => element.ValueKind == JsonValueKind.Object
        && element.TryGetProperty(key, out var value) ? value : default;
    private static string Text(JsonElement value) => value.ValueKind == JsonValueKind.String ? value.GetString() ?? "" : "";

    /// <summary>RFC4180 quoting; neutralize spreadsheet formulas only for text, not negative numeric values.</summary>
    internal static string Cell(JsonElement value)
    {
        if (value.ValueKind is JsonValueKind.Null or JsonValueKind.Undefined) return "";
        if (value.ValueKind == JsonValueKind.Number)
            return value.TryGetDouble(out var n) && double.IsFinite(n) ? value.GetRawText() : "";
        string text = value.ValueKind == JsonValueKind.String ? value.GetString() ?? "" : value.GetRawText();
        var trimmed = text.TrimStart();
        if (trimmed.Length > 0 && "=+-@".Contains(trimmed[0]) || text.Length > 0 && "\t\r\n".Contains(text[0])) text = "'" + text;
        return "\"" + text.Replace("\"", "\"\"") + "\"";
    }

    internal static void Validate(JsonElement response, JsonElement[] rows)
    {
        if (Text(Field(response, "frequency")) != "daily" || rows.Length == 0)
            throw new InvalidDataException("Daily nonempty export required");
        string previous = "", start = Text(Field(response, "startDate")), end = Text(Field(response, "endDate"));
        foreach (var row in rows)
        {
            string day = Text(Field(row, "tradeDate"));
            if (!DateOnly.TryParseExact(day, "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out _)
                || string.CompareOrdinal(day, previous) <= 0 || string.CompareOrdinal(day, start) < 0 || string.CompareOrdinal(day, end) > 0)
                throw new InvalidDataException("Invalid export dates");
            previous = day;
        }
        // A viewport must be a complete slice of the original response, not sampled geometry.
        var original = Field(response, "items");
        if (original.ValueKind != JsonValueKind.Array)
            throw new InvalidDataException("Original daily rows required");
        string first = Text(Field(rows[0], "tradeDate")), last = Text(Field(rows[^1], "tradeDate"));
        previous = "";
        int matched = 0;
        foreach (var row in original.EnumerateArray())
        {
            string day = Text(Field(row, "tradeDate"));
            if (!DateOnly.TryParseExact(day, "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out _)
                || string.CompareOrdinal(day, previous) <= 0
                || string.CompareOrdinal(day, start) < 0 || string.CompareOrdinal(day, end) > 0)
                throw new InvalidDataException("Invalid original daily dates");
            previous = day;
            if (string.CompareOrdinal(day, first) < 0 || string.CompareOrdinal(day, last) > 0) continue;
            if (matched >= rows.Length || !JsonElement.DeepEquals(row, rows[matched]))
                throw new InvalidDataException("Export must match every original row in the selected range");
            matched++;
        }
        if (matched != rows.Length)
            throw new InvalidDataException("Export rows missing from original response");
    }

    internal static void WriteCsv(TextWriter writer, JsonElement response, JsonElement[] rows)
    {
        Validate(response, rows);
        writer.WriteLine(string.Join(",", ContextFields.Concat(RowFields)
            .Concat(Metrics.Select(m => m + "_expensivePercentile")).Concat(Quantiles.Select(q => "band_" + q))));
        foreach (var row in rows)
        {
            var cells = ContextFields.Select(k => Field(response, k)).Concat(RowFields.Select(k => Field(row, k)))
                .Concat(Metrics.Select(k => Field(Field(row, "percentiles"), k)))
                .Concat(Quantiles.Select(k => Field(Field(row, "bands"), k)));
            writer.WriteLine(string.Join(",", cells.Select(Cell)));
        }
    }

    internal static string Metadata(JsonElement response, JsonElement[] rows)
    {
        Validate(response, rows);
        var metadata = new Dictionary<string, object?>
        {
            ["schemaVersion"] = 1, ["frequency"] = "daily", ["rowCount"] = rows.Length,
            ["exportStartDate"] = Text(Field(rows[0], "tradeDate")), ["exportEndDate"] = Text(Field(rows[^1], "tradeDate")),
            ["exportedAt"] = DateTimeOffset.UtcNow.ToString("O"),
            ["missingValueEncoding"] = "CSV empty field; not zero",
            ["textSafety"] = "CSV formula-like text prefixed with apostrophe; numeric values unchanged",
            ["sampling"] = "none",
            ["units"] = new { closePrice = "index_points", peSource = "ratio_x", peTtm = "ratio_x", peLyr = "ratio_x", pb = "ratio_x",
                psTtm = "ratio_x", dividendYield = "percent", percentiles = "expensiveness_0_100", bands = "index_points" }
        };
        foreach (var key in ContextFields.Concat(new[] { "thresholdConfig", "modelWeights", "modelScope", "dataCompleteness" }))
        {
            var value = Field(response, key);
            metadata[key] = value.ValueKind == JsonValueKind.Undefined ? null : value;
        }
        return JsonSerializer.Serialize(metadata, new JsonSerializerOptions { WriteIndented = true });
    }
}
