using System.Globalization;
using System.Text.Json;

namespace GuanlanDesktop.Controls;

/// <summary>Read-only presentation of server statistics; never derives valuation from prices.</summary>
internal static class ChartRegimeStatistics
{
    internal sealed record LevelRow(string Label, double? Days, double? Share);
    internal sealed record Presentation(string Start, string End, IReadOnlyList<LevelRow> Levels,
        double? MissingDays, string LastLow, string LastHigh, double? Duration, bool Available);

    /// <summary>Project server values without recomputing ranks or normalizing away gaps.</summary>
    internal static Presentation Read(JsonElement response)
    {
        string Text(JsonElement obj, string key) => obj.ValueKind == JsonValueKind.Object
            && obj.TryGetProperty(key, out var v) && v.ValueKind == JsonValueKind.String
            ? v.GetString() ?? "—" : "—";
        double? Number(JsonElement obj, string key) => obj.ValueKind == JsonValueKind.Object
            && obj.TryGetProperty(key, out var v) && v.ValueKind == JsonValueKind.Number
            && v.TryGetDouble(out var n) && double.IsFinite(n) && n >= 0 ? n : null;
        if (response.ValueKind != JsonValueKind.Object
            || !response.TryGetProperty("statistics", out var stats) || stats.ValueKind != JsonValueKind.Object)
            return new("—", "—", [], null, "—", "—", null, false);
        var levels = new List<LevelRow>();
        if (response.TryGetProperty("thresholdConfig", out var config) && config.ValueKind == JsonValueKind.Object
            && config.TryGetProperty("levels", out var configured) && configured.ValueKind == JsonValueKind.Array)
            foreach (var level in configured.EnumerateArray())
            {
                string label = Text(level, "label");
                stats.TryGetProperty(label, out var item);
                var days = Number(item, "tradingDays");
                var share = Number(item, "shareOfAllTradingDays");
                // Invalid metadata cannot become a full progress bar or fractional trading day.
                levels.Add(new(label, days is {} d && d == Math.Truncate(d) ? d : null,
                    share is <= 100 ? share : null));
            }
        bool known = response.TryGetProperty("items", out var items) && items.ValueKind == JsonValueKind.Array
            && items.GetArrayLength() > 0 && Text(items[items.GetArrayLength() - 1], "valuationLevel") != "—";
        return new(Text(response, "startDate"), Text(response, "endDate"), levels,
            Number(stats, "missingTradingDays"), Text(stats, "lastLowDate"), Text(stats, "lastHighDate"),
            known ? Number(stats, "currentDuration") : null, true);
    }

    public static string Describe(JsonElement response)
    {
        if (!response.TryGetProperty("statistics", out var stats) || stats.ValueKind != JsonValueKind.Object)
            return "阶段统计尚未返回";
        string Text(JsonElement obj, string key) => obj.TryGetProperty(key, out var value)
            && value.ValueKind == JsonValueKind.String ? value.GetString() ?? "—" : "—";
        double? Number(JsonElement obj, string key) => obj.TryGetProperty(key, out var value)
            && value.ValueKind == JsonValueKind.Number && value.TryGetDouble(out var n) && double.IsFinite(n) ? n : null;
        string Format(JsonElement obj, string key, string format) => Number(obj, key) is { } n
            ? n.ToString(format, CultureInfo.InvariantCulture) : "—";
        var lines = new List<string> { $"查询区间 {Text(response, "startDate")} — {Text(response, "endDate")}",
            "状态 · 日数 · 占全部已有行情日期比例" };
        foreach (var level in response.GetProperty("thresholdConfig").GetProperty("levels").EnumerateArray())
        {
            string label = Text(level, "label");
            if (stats.TryGetProperty(label, out var item) && item.ValueKind == JsonValueKind.Object)
                lines.Add($"{label}   {Format(item, "tradingDays", "N0")} 天   {Format(item, "shareOfAllTradingDays", "F2")}%");
        }
        lines.Add($"缺少可判定估值：{Format(stats, "missingTradingDays", "N0")} 天（不归入五档）");
        lines.Add($"最近低估阶段起点：{Text(stats, "lastLowDate")}   最近高估阶段起点：{Text(stats, "lastHighDate")}");
        var items = response.GetProperty("items");
        bool currentKnown = items.GetArrayLength() > 0 && Text(items[items.GetArrayLength() - 1], "valuationLevel") != "—";
        lines.Add(currentKnown ? $"区间末日状态已持续：{Format(stats, "currentDuration", "N0")} 个已有行情日"
            : "区间末日估值缺失，当前状态持续时间不可判定");
        lines.Add("统计范围为完整查询区间，不随图表局部缩放改变；日期覆盖不等于交易日历完整。");
        return string.Join("\n", lines);
    }
}
