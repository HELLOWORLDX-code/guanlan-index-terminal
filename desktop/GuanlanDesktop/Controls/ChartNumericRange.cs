namespace GuanlanDesktop.Controls;

/// <summary>Presentation-only padding for a constant series; never changes observations.</summary>
public static class ChartNumericRange
{
    public static (double Minimum, double Maximum) ExpandConstant(double minimum, double maximum, bool logarithmic)
    {
        if (minimum != maximum) return (minimum, maximum);
        // Log values are already transformed. Linear price/ratio scales need
        // proportional breathing room instead of a misleading 0.02-point span.
        double padding = logarithmic ? .01 : Math.Max(Math.Abs(minimum) * .01, .01);
        return (minimum - padding, maximum + padding);
    }
}
