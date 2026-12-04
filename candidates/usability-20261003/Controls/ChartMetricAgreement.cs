using System.Text.Json;

namespace GuanlanDesktop.Controls;

internal sealed record ChartMetricAgreement(string Heading, string Details)
{
    internal string Text => string.IsNullOrEmpty(Details) ? Heading : Heading + "\n" + Details;

    private static readonly (string Key, string Field, string Label, string Family)[] Metrics =
    [("pe_source", "peSource", "PE（来源口径）", "pe"), ("pe_ttm", "peTtm", "PE-TTM", "pe"),
     ("pe_lyr", "peLyr", "PE 静态", "pe"), ("pb", "pb", "PB", "pb"),
     ("ps_ttm", "psTtm", "PS-TTM", "ps"), ("dividend_yield", "dividendYield", "股息率", "dy")];

    /// <summary>
    /// Describes the existing ranks of one accepted daily row; never calculates
    /// ranks, votes, a composite or formal eligibility. Caller owns admission and
    /// passes levels from the same published response. DY ranks are already in
    /// expensiveness direction. PE definitions are one family, not three votes.
    /// </summary>
    internal static ChartMetricAgreement Build(JsonElement row, IReadOnlyList<JsonElement> levels,
        IReadOnlySet<string> hidden)
    {
        var tiers = new List<(double Ceiling, string Label)>();
        var labels = new HashSet<string>(StringComparer.Ordinal);
        double previous = 0;
        foreach (var level in levels)
        {
            if (level.ValueKind != JsonValueKind.Object
                || !level.TryGetProperty("ceiling", out var ceiling) || ceiling.ValueKind != JsonValueKind.Number
                || !ceiling.TryGetDouble(out var value) || !double.IsFinite(value) || value <= previous || value > 100
                || !level.TryGetProperty("label", out var label) || label.ValueKind != JsonValueKind.String
                || string.IsNullOrWhiteSpace(label.GetString()) || !labels.Add(label.GetString()!))
                return new("同日分档比较暂不可用 · 阈值待核验", "");
            tiers.Add((value, label.GetString()!)); previous = value;
        }
        if (tiers.Count != 5 || previous != 100)
            return new("同日分档比较暂不可用 · 阈值待核验", "");

        var observed = new List<(string Family, int Tier, string Caption)>();
        foreach (var metric in Metrics)
        {
            if (hidden.Contains(metric.Key) || ChartComparisonAvailability.Rank(row, metric.Key) is not { } rank
                || row.ValueKind != JsonValueKind.Object || !row.TryGetProperty(metric.Field, out var raw)
                || raw.ValueKind != JsonValueKind.Number || !raw.TryGetDouble(out var value) || !double.IsFinite(value)
                || (metric.Key == "dividend_yield" ? value < 0 : value <= 0)) continue;
            int tier = tiers.FindIndex(level => rank <= level.Ceiling);
            observed.Add((metric.Family, tier, metric.Label + " " + tiers[tier].Label));
        }
        int families = observed.Select(item => item.Family).Distinct(StringComparer.Ordinal).Count();
        string details = string.Join(" · ", observed.Select(item => item.Caption));
        bool peConflict = observed.Where(item => item.Family == "pe").Select(item => item.Tier).Distinct().Count() > 1;
        if (families < 2)
            return new("同日比较不足 · 已显示有效指标不足2类" + (peConflict ? "（PE口径分档不同）" : ""), details);
        if (peConflict)
            return new("已显示有效指标 · PE口径分档不同，暂不概括跨指标一致", details);
        bool same = observed.Select(item => item.Tier).Distinct().Count() == 1;
        return new($"已显示有效指标 · 同日分档{(same ? "一致" : "不同")}（{families}类）", details);
    }
}
