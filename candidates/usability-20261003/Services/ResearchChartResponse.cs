using System.Globalization;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

namespace GuanlanDesktop.Services;

/// <summary>Validates the native reader's response before any chart state is published.</summary>
public static class ResearchChartResponse
{
    // Same reviewed routing manifest as the Python query adapter. A UI short
    // code is resolved uniquely; never accept arbitrary matching prefixes.
    internal const string RoutesPath = @"E:\观澜指数估值软件\guanlan\data\monitoring_300_index_routes.v1.json";
    private const string RoutesHash = "62C8566A3B84730DD41E1B54D567162F50D9965F2F2FF9807E555AA22284E83A";
    internal static string ResolveCode(string code, byte[]? manifest = null)
    {
        if (string.IsNullOrWhiteSpace(code) || code.Contains("930903", StringComparison.Ordinal))
            throw new IOException("invalid_or_prohibited_index");
        if (code.Contains('.')) return code;
        if (manifest is null)
        {
            if (new FileInfo(RoutesPath).Length > 1024 * 1024) throw new IOException("route_manifest_oversized");
            manifest = File.ReadAllBytes(RoutesPath);
        }
        if (Convert.ToHexString(SHA256.HashData(manifest)) != RoutesHash)
            throw new IOException("route_manifest_changed");
        using var doc = JsonDocument.Parse(Encoding.UTF8.GetString(manifest).TrimStart('\uFEFF'));
        var matches = doc.RootElement.GetProperty("routes").EnumerateArray()
            .Select(r => r.GetProperty("canonical_code").GetString()!)
            .Where(c => c.Split('.')[0] == code || c.Replace(".", "") == code).ToArray();
        if (matches.Length != 1) throw new IOException("index_identity_missing_or_ambiguous");
        return matches[0];
    }

    public static JsonElement[] Read(JsonElement response, string code, string metric,
        string mode, string period, string perspective, string? start, string? end,
        CancellationToken cancellation = default)
    {
        cancellation.ThrowIfCancellationRequested();
        static string Text(JsonElement row, string key) => row.TryGetProperty(key, out var v)
            && v.ValueKind == JsonValueKind.String ? v.GetString() ?? "" : "";
        static bool Date(string value) => DateOnly.TryParseExact(value, "yyyy-MM-dd",
            CultureInfo.InvariantCulture, DateTimeStyles.None, out _);
        if (response.ValueKind != JsonValueKind.Object) throw new IOException("chart_response_invalid");
        if (Text(response, "indexCode") != ResolveCode(code)) throw new IOException("chart_identity_mismatch");
        if (Text(response, "frequency") != "daily") throw new IOException("daily_frequency_required");
        var first = Text(response, "startDate");
        var last = Text(response, "endDate");
        if (Text(response, "metric") != metric || Text(response, "chartMode") != mode
            || Text(response, "percentilePeriod") != period
            || Text(response, "calculationMode") != (perspective == "pit" ? "point_in_time" : perspective)
            || start is not null && first != start || end is not null && last != end)
            throw new IOException("chart_query_mismatch");
        if (!Date(first) || !Date(last) || string.CompareOrdinal(first, last) > 0)
            throw new IOException("chart_range_invalid");
        if (!response.TryGetProperty("items", out var items) || items.ValueKind != JsonValueKind.Array)
            throw new IOException("chart_items_invalid");
        string previous = "";
        var rows = new List<JsonElement>(items.GetArrayLength());
        foreach (var row in items.EnumerateArray())
        {
            cancellation.ThrowIfCancellationRequested();
            if (row.ValueKind != JsonValueKind.Object) throw new IOException("daily_row_invalid");
            var day = Text(row, "tradeDate");
            if (!Date(day) || string.CompareOrdinal(day, previous) <= 0
                || string.CompareOrdinal(day, first) < 0 || string.CompareOrdinal(day, last) > 0)
                throw new IOException("daily_dates_invalid");
            // Clone every original daily row, preserving nulls and all fields.
            // Rendering may sample geometry; this reader must never sample data.
            rows.Add(row.Clone());
            previous = day;
        }
        ResearchChartValues.Validate(response, rows, metric, mode, cancellation);
        return rows.ToArray();
    }
}
