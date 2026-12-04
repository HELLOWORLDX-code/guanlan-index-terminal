namespace GuanlanDesktop.Controls;

/// <summary>
/// One authoritative list for every user-toggleable chart series. Keeping the
/// menu and persisted settings on the same contract prevents a supported
/// metric from becoming permanently hidden after data admission.
/// </summary>
internal static class ChartLegendSeries
{
    public static readonly IReadOnlyList<string> All =
    [
        "closePrice", "q10", "q30", "q50", "q70", "q90",
        "pe_source", "pe_ttm", "pe_lyr", "pb", "ps_ttm",
        "dividend_yield", "composite",
    ];

    private static readonly IReadOnlyDictionary<string, string> Labels = new Dictionary<string, string>(StringComparer.Ordinal)
    {
        ["closePrice"] = "指数点位",
        ["q10"] = "10%估值线",
        ["q30"] = "30%估值线",
        ["q50"] = "50%估值线",
        ["q70"] = "70%估值线",
        ["q90"] = "90%估值线",
        ["pe_source"] = "PE（来源口径）",
        ["pe_ttm"] = "PE-TTM",
        ["pe_lyr"] = "PE 静态",
        ["pb"] = "PB",
        ["ps_ttm"] = "PS-TTM",
        ["dividend_yield"] = "股息率",
        ["composite"] = "综合估值",
    };

    public static string Label(string key) => Labels.TryGetValue(key, out var label) ? label : throw new ArgumentOutOfRangeException(nameof(key));
}
