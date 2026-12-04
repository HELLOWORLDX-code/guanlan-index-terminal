namespace GuanlanDesktop.Controls;

internal sealed record ChartEmptyStateText(string Title, string Detail, string Action, string ActionKind);

internal static class ChartEmptyState
{
    internal static ChartEmptyStateText Resolve(bool rawAvailable, bool availableElsewhere,
        double samples, double minimum, string calculationMode, string chartMode)
    {
        if (chartMode == "comparison")
            return new("当前视窗无可比较的估值分位",
                "原始点位仍可查看；至少一条可见估值分位通过校验后才能比较。",
                "查看指数点位", "close");
        bool valuationMode = chartMode != "raw";
        bool shortSample = rawAvailable && valuationMode && minimum > 0 && samples < minimum;
        if (shortSample && calculationMode == "point_in_time")
            return new("当时估值样本不足",
                $"PIT 样本 {samples:N0} / {minimum:N0}。同日采集会随每日更新自动累积。",
                "查看当前视角", "current");
        if (shortSample && calculationMode == "current")
            return new("历史样本不足，暂不计算分位",
                $"当前有效样本 {samples:N0} / {minimum:N0}。可扩大查询范围，或查看原始指标。",
                "查看原始指标", "raw");
        if (rawAvailable)
            return new("原始指标已保留，当前计算尚未就绪", "估值暂不可计算，详见数据状态。",
                "查看原始指标", "raw");
        if (availableElsewhere)
            return new("当前时间区间没有可用指标", "其他日期已有记录，可以直接定位查看。",
                "查看已有指标", "locate");
        return new("当前指标暂无可绘制的历史数据", "点位历史与估值历史不同；缺失指标不会用零值代替。",
            "查看指数点位", "close");
    }
}
