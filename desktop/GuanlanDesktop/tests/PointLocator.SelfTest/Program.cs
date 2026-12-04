using GuanlanDesktop.Controls;

int checks = 0;
void Equal(int actual, int expected, string message)
{ checks++; if (actual != expected) throw new Exception($"{message}: {actual} != {expected}"); }

double[] trading = [65, 165, 265, 365, 465];
Equal(ChartPointLocator.Nearest(-100, 0, 4, i => trading[i]), 0, "left edge");
Equal(ChartPointLocator.Nearest(900, 0, 4, i => trading[i]), 4, "right edge");
Equal(ChartPointLocator.Nearest(164, 0, 4, i => trading[i]), 1, "hover nearest row");
Equal(ChartPointLocator.Nearest(215, 0, 4, i => trading[i]), 2, "midpoint selects later row");
Equal(ChartPointLocator.Nearest(80, 1, 3, i => trading[i]), 1, "zoomed viewport clamps left");
Equal(ChartPointLocator.Nearest(500, 1, 3, i => trading[i]), 3, "zoomed viewport clamps right");

// Natural-day pixels preserve a weekend/holiday gap but still return only real rows.
double[] calendar = [65, 105, 225, 265, 305]; // Fri, Mon, then a longer closure.
Equal(ChartPointLocator.Nearest(160, 0, 4, i => calendar[i]), 1, "weekend gap selects Friday-side row");
Equal(ChartPointLocator.Nearest(166, 0, 4, i => calendar[i]), 2, "weekend gap selects Monday-side row");
Equal(ChartPointLocator.Nearest(165, 0, 4, i => calendar[i]), 2, "calendar midpoint selects later real row");
Equal(ChartPointLocator.Nearest(225, 0, 4, i => calendar[i]), 2, "exact real trading row");
Equal(ChartPointLocator.Nearest(65, 0, 0, _ => 65), 0, "single-day tap");

foreach (Action invalid in new Action[] {
    () => ChartPointLocator.Nearest(double.NaN, 0, 1, i => trading[i]),
    () => ChartPointLocator.Nearest(100, -1, 1, i => trading[i]),
    () => ChartPointLocator.Nearest(100, 2, 1, i => trading[i]),
    () => ChartPointLocator.Nearest(100, 0, 1, i => 10 - i),
    () => ChartPointLocator.Nearest(100, 0, 1, _ => double.NaN),
})
{
    try { invalid(); throw new Exception("invalid point locator input accepted"); }
    catch (ArgumentException) { checks++; }
}

Console.WriteLine($"PASS {checks} mouse/touch point locator checks");
