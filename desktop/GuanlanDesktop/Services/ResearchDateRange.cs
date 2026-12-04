namespace GuanlanDesktop.Services;

/// <summary>Calendar date bounds for daily research queries, not resampling periods.</summary>
public static class ResearchDateRange
{
    public static IReadOnlyList<(string Key, string Label)> Presets { get; } =
        Array.AsReadOnly(new (string, string)[] {
            ("1m", "近1月"), ("3m", "近3月"), ("6m", "近6月"), ("ytd", "今年以来"),
            ("1y", "近 1 年"), ("3y", "近 3 年"), ("5y", "近 5 年"),
            ("10y", "近 10 年"), ("all", "全部历史") });

    // DateOnly clips month-end/leap-day boundaries correctly. Closed days remain
    // query boundaries only: the database, not this helper, supplies trading rows.
    public static DateOnly? Start(string range, DateOnly today) => range switch
    {
        "1m" => today.AddMonths(-1), "3m" => today.AddMonths(-3), "6m" => today.AddMonths(-6),
        "ytd" => new DateOnly(today.Year, 1, 1), "1y" => today.AddYears(-1),
        "3y" => today.AddYears(-3), "5y" => today.AddYears(-5), "10y" => today.AddYears(-10),
        "all" => null, _ => throw new ArgumentOutOfRangeException(nameof(range), range, "未知时间范围")
    };
}
