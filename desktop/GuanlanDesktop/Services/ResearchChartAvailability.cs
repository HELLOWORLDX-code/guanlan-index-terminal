namespace GuanlanDesktop.Services;

/// <summary>Separates observations from derived chart readiness; no financial gates are relaxed.</summary>
public static class ResearchChartAvailability
{
    public sealed record Coverage(int Drawable, int RawOnly, int Unavailable)
    {
        public string Label => $"可绘制 {Drawable:N0} 天 · 原始指标已有但计算未就绪 {RawOnly:N0} 天 · 无可用指标 {Unavailable:N0} 天";
    }

    public static Coverage Count(IEnumerable<(bool Drawable, bool RawAvailable)> observations)
    {
        int drawable = 0, rawOnly = 0, unavailable = 0;
        foreach (var item in observations)
            if (item.Drawable) drawable++;
            else if (item.RawAvailable) rawOnly++;
            else unavailable++;
        return new(drawable, rawOnly, unavailable);
    }
}
