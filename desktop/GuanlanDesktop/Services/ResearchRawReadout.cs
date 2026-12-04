using System.Globalization;

namespace GuanlanDesktop.Services;

/// <summary>Raw observations have units, not derived ranks or valuation conclusions.</summary>
public static class ResearchRawReadout
{
    public static string Value(double? value, string metric)
    {
        if (value is not { } number || !double.IsFinite(number)) return "—";
        var unit = metric == "close" ? " 点" : metric == "dividend_yield" ? "%" : "x";
        return number.ToString("N2", CultureInfo.InvariantCulture) + unit;
    }

    public static string Build(string date, double? close, string metric, string label, double? value)
        => metric == "close" ? $"{date} · 收盘 {Value(close, "close")}"
            : $"{date} · 收盘 {Value(close, "close")} · {label} {Value(value, metric)}";
}
