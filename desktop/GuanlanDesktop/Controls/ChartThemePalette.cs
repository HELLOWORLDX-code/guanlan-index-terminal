namespace GuanlanDesktop.Controls;

/// <summary>Immutable theme values; never mutates another chart's brushes.</summary>
internal readonly record struct ChartThemePalette(string Background, string Tooltip, string Text, string Muted)
{
    internal static ChartThemePalette For(bool light) => light
        ? new("#F7F9FC", "#FFFFFF", "#1E2632", "#596574")
        : new("#151A22", "#1C2430", "#F1F3F5", "#9CA8B8");

    internal static string Series(string color, bool light) => !light ? color : color.ToUpperInvariant() switch
    {
        "#55A4FF" => "#1765B5",
        "#AD98C9" => "#73518F",
        "#C8AD78" => "#806018",
        "#819BAC" => "#476678",
        "#69B7AE" => "#24766C",
        "#E4E8EF" => "#1E2632",
        _ => color
    };
}
