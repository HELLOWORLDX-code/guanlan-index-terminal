using System.Text.Json;
using GuanlanDesktop.Controls;

namespace GuanlanDesktop.Services;

/// <summary>
/// Display-only shape checks for the full native response, performed before
/// any visible state changes. Does not create, repair or admit financial data.
/// ResearchChartResponse remains the identity/query/daily-value boundary.
/// </summary>
internal static class ChartPresentationContract
{
    internal static void Validate(JsonElement response)
    {
        static IOException Invalid() => new("chart_presentation_invalid");
        static JsonElement Required(JsonElement parent, string key, JsonValueKind kind)
        {
            if (parent.ValueKind != JsonValueKind.Object || !parent.TryGetProperty(key, out var value)
                || value.ValueKind != kind) throw Invalid();
            return value;
        }
        static void ObjectWhenPresent(JsonElement parent, string key)
        {
            if (parent.TryGetProperty(key, out var value) && value.ValueKind != JsonValueKind.Object)
                throw Invalid();
        }

        var config = Required(response, "thresholdConfig", JsonValueKind.Object);
        var levels = Required(config, "levels", JsonValueKind.Array);
        // This is the existing producer's five configurable tiers, not a new
        // set of fixed thresholds or an independent valuation classification.
        if (levels.GetArrayLength() != 5) throw Invalid();
        var labels = new HashSet<string>(StringComparer.Ordinal);
        double previous = 0;
        foreach (var level in levels.EnumerateArray())
        {
            string label = Required(level, "label", JsonValueKind.String).GetString()!;
            string color = Required(level, "color", JsonValueKind.String).GetString()!;
            if (string.IsNullOrWhiteSpace(label) || !labels.Add(label)
                || color.Length != 7 || color[0] != '#'
                || !color.AsSpan(1).ToArray().All(Uri.IsHexDigit)) throw Invalid();
            var ceiling = Required(level, "ceiling", JsonValueKind.Number);
            if (!ceiling.TryGetDouble(out var number) || !double.IsFinite(number)
                || number <= previous || number > 100) throw Invalid();
            previous = number;
        }
        if (previous != 100) throw Invalid();
        var segments = Required(response, "valuationSegments", JsonValueKind.Array);
        foreach (var segment in segments.EnumerateArray())
        {
            Required(segment, "level", JsonValueKind.String);
            Required(segment, "startDate", JsonValueKind.String);
            Required(segment, "endDate", JsonValueKind.String);
        }
        var data = Required(response, "dataCompleteness", JsonValueKind.Object);
        // An absent optional coverage map means no coverage summary. A present
        // null/scalar is not a map and must not throw after the UI has published.
        ObjectWhenPresent(data, "metricCoverage");
        if (data.TryGetProperty("metricCoverage", out var metrics))
            foreach (var key in new[] { "pe_source", "pe_ttm", "pe_lyr", "pb",
                "earnings_yield", "ps_ttm", "dividend_yield" }) ObjectWhenPresent(metrics, key);
        try { _ = ChartMetricCoverage.Read(response); }
        catch (Exception ex) when (ex is InvalidDataException or InvalidOperationException or FormatException)
        { throw Invalid(); }
        // The existing history publisher tolerates omission, not an explicit
        // null/scalar. Counts with the wrong JSON type must not reach TryGetInt32.
        ObjectWhenPresent(response, "historyCoverage");
        if (response.TryGetProperty("historyCoverage", out var history)
            && history.TryGetProperty("pointCount", out var count)
            && (count.ValueKind != JsonValueKind.Number || !count.TryGetInt32(out _))) throw Invalid();
        if (response.TryGetProperty("latestObservation", out var observation)
            && observation.ValueKind == JsonValueKind.Object
            && observation.TryGetProperty("missingReason", out var reasons)
            && reasons.ValueKind == JsonValueKind.Object)
            foreach (var reason in reasons.EnumerateObject())
                if (reason.Value.ValueKind is not (JsonValueKind.String or JsonValueKind.Null)) throw Invalid();
        // latestObservation/research may legitimately be missing or null. The
        // dated last-valid readers own those fields and retain their empty states.
    }
}
