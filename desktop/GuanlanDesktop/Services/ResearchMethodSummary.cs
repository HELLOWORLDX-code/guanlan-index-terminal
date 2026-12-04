using System.Globalization;
using System.Text.Json;
using GuanlanDesktop.Models;

namespace GuanlanDesktop.Services;

public sealed record ResearchMethodObservation(string Label, string Value, double Percentile, string State)
{
    public string Band { get; init; } = "";
    public string DistanceToNext { get; init; } = "";
}
public sealed record ResearchMethodReadout(string Method, string Verdict, string Details)
{
    public string DateLabel { get; init; } = "";
    public IReadOnlyList<ResearchMethodObservation> Observations { get; init; } = [];
}

/// <summary>Explain the existing registered model and its leading observable fields.
/// This is a current-snapshot relative valuation readout, not a new fair-value model.
/// Missing primary fields never fall back to a convenient unrelated metric.</summary>
public static class ResearchMethodSummary
{
    private static readonly Dictionary<string, (string Key, string Label, string Unit)> Fields = new()
    {
        ["PE"] = ("pe_ttm", "PE-TTM", "x"), ["PB"] = ("pb", "PB", "x"),
        ["PS"] = ("ps_ttm", "PS-TTM", "x"), ["DY"] = ("dividend_yield", "股息率 TTM", "%")
    };

    public static ResearchMethodReadout Build(AutomaticAssessmentPlan? plan, JsonElement response, DateOnly today)
    {
        if (plan is null || !plan.IsModelRegistered)
            return new("估值方法待确认", "暂不能判断贵贱", "尚无可用的逐指数模型，不套用统一 PE。");
        var components = plan.EvaluationComponents.Where(c => c.Role == "valuation" && c.WeightBps > 0).ToArray();
        if (components.Length == 0)
            return new(plan.ModelFamily, "该策略不宜用单一估值指标判贵贱", "需结合策略表现与风险评估。");
        var leading = components.Where(c => c.WeightBps == components.Max(c => c.WeightBps)).ToArray();
        var method = "优先观察：" + string.Join(" + ", leading.Select(c => Fields.TryGetValue(c.Metric, out var f) ? f.Label : c.Metric));
        var auxiliary = components.Except(leading).Select(c => c.Metric).ToArray();
        // Keep the full registered policy in the model, not in a transient flyout.
        var details = (auxiliary.Length > 0 ? $"辅助指标：{string.Join("、", auxiliary)}\n" : "") +
            "按模型权重选取主指标。\n全部有效历史 · 当前视角\n历史相对贵贱，不代表内在价值。";
        if (response.ValueKind != JsonValueKind.Object
            || !response.TryGetProperty("latestResearch", out var latest) || latest.ValueKind != JsonValueKind.Object
            || !latest.TryGetProperty("tradeDate", out var dayElement)
            || dayElement.ValueKind != JsonValueKind.String
            || !DateOnly.TryParseExact(dayElement.GetString(), "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out var day)
            || day > today)
            return new(method, "暂无有效日期，暂不能判断贵贱", details);
        if (!IsCurrentHistory(latest))
            return new(method, "估值统计口径不一致，暂不能判断贵贱", details);
        string dateLabel = day == today ? $"今日 {day:yyyy-MM-dd}" : $"最新数据 {day:yyyy-MM-dd}";
        // A sanitized null can mean an invalid observed multiple, not a late
        // publication. Do not hide a non-positive PE behind an older good value.
        foreach (var component in leading)
        {
            if (!Fields.TryGetValue(component.Metric, out var observedField)) continue;
            var raw = Read(latest, "rawValues", observedField.Key);
            if (raw is not null && raw <= 0)
            {
                var reason = component.Metric == "PE" && raw < 0
                    ? "整体盈利为负，PE不适用" : $"{observedField.Label} 为零或异常，不适用";
                return new(method, $"{dateLabel} · {reason}", details) { DateLabel = dateLabel };
            }
        }
        // Only a single primary metric can use an independently dated reference.
        // Multi-primary models must not silently blend different observation dates.
        if (leading.Length == 1 && Fields.TryGetValue(leading[0].Metric, out var primary)
            && Read(latest, "values", primary.Key) is null
            && response.TryGetProperty("latestMetricResearch", out var references)
            && references.ValueKind == JsonValueKind.Object
            && references.TryGetProperty(primary.Key, out var reference)
            && reference.ValueKind == JsonValueKind.Object
            && reference.TryGetProperty("tradeDate", out var referenceDate)
            && referenceDate.ValueKind == JsonValueKind.String
            && DateOnly.TryParseExact(referenceDate.GetString(), "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out var priorDay)
            && priorDay < day
            && IsCurrentHistory(reference))
        {
            latest = reference;
            dateLabel = $"行情 {day:yyyy-MM-dd} · 当日指标不可用\n估值日期 {priorDay:yyyy-MM-dd}";
        }
        var observations = new List<string>();
        var cells = new List<ResearchMethodObservation>();
        foreach (var component in leading)
        {
            if (!Fields.TryGetValue(component.Metric, out var field))
                return new(method, $"{dateLabel} · 主指标尚未接入，暂不能判断贵贱", details);
            var value = Read(latest, "values", field.Key);
            var rank = Read(latest, "percentiles", field.Key);
            var count = Read(latest, "sampleCounts", field.Key);
            if (value is null || value <= 0 || rank is null || rank < 0 || rank > 100 || count is null || count < plan.MinimumHistoryPoints)
                return new(method, $"{dateLabel} · {field.Label} 数据不足，暂不能判断贵贱", details);
            // Read thresholds from the same backend configuration as the chart.
            var band = ReadBand(response, rank.Value);
            if (band is null) return new(method, "估值阈值不可用，暂不能判断贵贱", details);
            observations.Add($"{field.Label} {value:N2}{field.Unit} · {band.Value.Label}（历史分位 {rank:N2}%）");
            cells.Add(new(field.Label, $"{value:N2}{field.Unit}", rank.Value, band.Value.Label)
            {
                Band = $"{band.Value.Floor:N0}%–{band.Value.Ceiling:N0}%",
                DistanceToNext = band.Value.Ceiling >= 100
                    ? "已处最高估值档"
                    : $"距下一档 {Math.Max(0, band.Value.Ceiling - rank.Value):N2} 个百分点"
            });
        }
        return new(method, dateLabel + " · " + string.Join("；", observations), details)
        { DateLabel = dateLabel, Observations = cells };
    }

    private static bool IsCurrentHistory(JsonElement value) =>
        value.ValueKind == JsonValueKind.Object
        && value.TryGetProperty("calculationMode", out var mode) && mode.ValueKind == JsonValueKind.String
        && mode.GetString() == "current"
        && value.TryGetProperty("percentilePeriod", out var period) && period.ValueKind == JsonValueKind.String
        && period.GetString() == "all";

    private static (string Label, double Floor, double Ceiling)? ReadBand(JsonElement response, double rank)
    {
        if (!response.TryGetProperty("thresholdConfig", out var config) || config.ValueKind != JsonValueKind.Object
            || !config.TryGetProperty("levels", out var levels) || levels.ValueKind != JsonValueKind.Array) return null;
        (string Label, double Floor, double Ceiling)? result = null;
        double previous = 0;
        var labels = new HashSet<string>(StringComparer.Ordinal);
        // Validate the complete configuration before admitting any conclusion;
        // a valid first bucket cannot hide malformed later thresholds.
        foreach (var row in levels.EnumerateArray())
        {
            if (row.ValueKind != JsonValueKind.Object
                || !row.TryGetProperty("ceiling", out var ceiling) || ceiling.ValueKind != JsonValueKind.Number
                || !ceiling.TryGetDouble(out var limit) || !double.IsFinite(limit) || limit <= previous || limit > 100
                || !row.TryGetProperty("label", out var label) || label.ValueKind != JsonValueKind.String
                || string.IsNullOrWhiteSpace(label.GetString()) || !labels.Add(label.GetString()!)) return null;
            if (result is null && rank <= limit) result = (label.GetString()!, previous, limit);
            previous = limit;
        }
        return previous == 100 ? result : null;
    }

    private static double? Read(JsonElement root, string group, string key) =>
        root.TryGetProperty(group, out var g) && g.ValueKind == JsonValueKind.Object && g.TryGetProperty(key, out var v)
        && v.ValueKind == JsonValueKind.Number && v.TryGetDouble(out var n) && double.IsFinite(n) ? n : null;
}
