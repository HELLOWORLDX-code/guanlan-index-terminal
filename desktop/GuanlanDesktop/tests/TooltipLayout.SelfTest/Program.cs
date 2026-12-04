using GuanlanDesktop.Controls;
int passed = 0;
void Check(bool ok, string label) { if (!ok) throw new Exception(label); passed++; Console.WriteLine("PASS " + label); }
Check(ChartTooltipPlacement.Width(1200) == 340, "wide canvas retains readable width");
Check(ChartTooltipPlacement.Width(160) == 144, "narrow canvas has no forced 180px overflow");
var left = ChartTooltipPlacement.Place(1200, 420, 100, 340, 300);
Check(left == (114, 24), "left data point uses right side");
var right = ChartTooltipPlacement.Place(1200, 420, 1100, 340, 300);
Check(right.Left + 340 < 1100, "right point remains uncovered by left-flipped tooltip");
Check(ChartTooltipPlacement.Place(1200, 420, 500, 340, 400).Top == 12, "tall tooltip moves up to fit");
Check(ChartTooltipPlacement.Place(1200, 420, 500, 340, 500).Top == 8, "oversized content top stays accessible");
Check(ChartTooltipPlacement.Place(160, 420, 100, 144, 300).Left == 8, "narrow canvas side margins");
foreach (double canvas in new[] { 160d, 320d, 600d, 1200d, 2400d })
    foreach (double x in new[] { -100d, 0d, 100d, 500d, 2400d })
    {
        double width = ChartTooltipPlacement.Width(canvas);
        var at = ChartTooltipPlacement.Place(canvas, 420, x, width, 300);
        if (at.Left < 8 || at.Left + width > canvas - 8 || at.Top < 8 || at.Top + 300 > 412)
            throw new Exception("Tooltip escaped bounds");
    }
Check(true, "25 viewport and pointer combinations stay inside bounds");
var invalid = ChartTooltipPlacement.Place(double.NaN, double.PositiveInfinity, double.NaN, 340, 300);
Check(double.IsFinite(invalid.Left) && double.IsFinite(invalid.Top), "invalid layout sizes are finite");
Console.WriteLine($"{passed} tooltip placement checks passed");
Check(ChartTooltipPlacement.Width(1200, true) == 520, "band tooltip gains room for divided values");
Check(ChartTooltipPlacement.Width(320, true) == 304, "band tooltip respects narrow canvas");
Check(ChartTooltipPlacement.BandColumns(520) == 3, "wide band values use two rows");
Check(ChartTooltipPlacement.BandColumns(340) == 2, "medium band values use three rows");
Check(ChartTooltipPlacement.BandColumns(280) == 1, "compact band values retain readable width");
Check(ChartTooltipPlacement.BandColumns(double.NaN) == 1, "unmeasured surface uses safe single column");
foreach (double canvas in new[] { 160d, 320d, 600d, 1200d })
{
    double width = ChartTooltipPlacement.Width(canvas, true);
    var at = ChartTooltipPlacement.Place(canvas, 600, canvas - 20, width, 400);
    Check(at.Left >= 8 && at.Left + width <= canvas - 8, "band width remains inside " + canvas);
}
Console.WriteLine($"{passed} total layout checks passed");
double Luminance(string hex)
{
    double Channel(int start)
    {
        double value = Convert.ToInt32(hex.Substring(start, 2), 16) / 255d;
        return value <= .04045 ? value / 12.92 : Math.Pow((value + .055) / 1.055, 2.4);
    }
    return .2126 * Channel(1) + .7152 * Channel(3) + .0722 * Channel(5);
}
double Contrast(string a, string b)
{
    double x = Luminance(a), y = Luminance(b);
    return (Math.Max(x, y) + .05) / (Math.Min(x, y) + .05);
}
var darkBefore = ChartThemePalette.For(false);
foreach (bool light in new[] { false, true })
{
    var palette = ChartThemePalette.For(light);
    foreach (string background in new[] { palette.Background, palette.Tooltip })
    {
        Check(Contrast(palette.Text, background) >= 4.5, "primary text contrast " + light);
        Check(Contrast(palette.Muted, background) >= 4.5, "secondary text contrast " + light);
        foreach (string series in new[] { "#55A4FF", "#AD98C9", "#C8AD78", "#819BAC", "#69B7AE", "#E4E8EF" })
            Check(Contrast(ChartThemePalette.Series(series, light), background) >= 4.5, "series legend contrast " + light + series);
    }
}
Check(ChartThemePalette.For(false) == darkBefore, "light theme does not mutate dark palette");
Check(ChartThemePalette.Series("#C8AD78", false) == "#C8AD78", "existing dark series colors retained");
Console.WriteLine($"{passed} layout and palette checks passed");
