namespace GuanlanDesktop.Services;

/// <summary>
/// Maps a user's local research question to a small, reviewable set of
/// fact-only topics. It performs no model call, persistence, telemetry or
/// external I/O. Callers must use the returned topic to select a response
/// built only from already verified local projections.
/// </summary>
public static class LocalResearchQuestionRouter
{
    public const string Facts = "facts";
    public const string AssessmentMethod = "assessment_method";
    public const string ValuationGate = "valuation_gate";
    public const string Boundary = "boundary";
    public const string NextSteps = "next_steps";
    public const string DataCompleteness = "data_completeness";
    public const string WatchlistComparison = "watchlist_comparison";

    public static string ResolveTopic(string? question)
    {
        var normalized = question?.Trim();
        if (string.IsNullOrEmpty(normalized)) return Facts;
        if (normalized.Contains("自选", StringComparison.Ordinal)
            || normalized.Contains("对比", StringComparison.Ordinal)
            || normalized.Contains("比较", StringComparison.Ordinal)) return WatchlistComparison;
        if (normalized.Contains("数据不全", StringComparison.Ordinal)
            || normalized.Contains("数据完整", StringComparison.Ordinal)
            || normalized.Contains("缺什么", StringComparison.Ordinal)
            || normalized.Contains("产品", StringComparison.Ordinal)
            || normalized.Contains("成分", StringComparison.Ordinal)
            || normalized.Contains("覆盖", StringComparison.Ordinal)) return DataCompleteness;
        if (normalized.Contains("下一步", StringComparison.Ordinal)
            || normalized.Contains("补齐", StringComparison.Ordinal)
            || normalized.Contains("核验", StringComparison.Ordinal)
            || normalized.Contains("需要什么", StringComparison.Ordinal)) return NextSteps;
        // Trading, return and other decision-oriented wording is always routed
        // to an explicit boundary response, never to a valuation interpretation.
        if (normalized.Contains("不能", StringComparison.Ordinal)
            || normalized.Contains("限制", StringComparison.Ordinal)
            || normalized.Contains("买", StringComparison.Ordinal)
            || normalized.Contains("卖", StringComparison.Ordinal)
            || normalized.Contains("收益", StringComparison.Ordinal)) return Boundary;
        if (normalized.Contains("未开放", StringComparison.Ordinal)
            || normalized.Contains("正式估值", StringComparison.Ordinal)
            || normalized.Contains("评分", StringComparison.Ordinal)
            || normalized.Contains("分位", StringComparison.Ordinal)) return ValuationGate;
        if (normalized.Contains("模型", StringComparison.Ordinal)
            || normalized.Contains("评估", StringComparison.Ordinal)
            || normalized.Contains("方法", StringComparison.Ordinal)
            || normalized.Contains("PE", StringComparison.OrdinalIgnoreCase)
            || normalized.Contains("PB", StringComparison.OrdinalIgnoreCase)
            || normalized.Contains("股息", StringComparison.Ordinal)) return AssessmentMethod;
        return Facts;
    }
}
