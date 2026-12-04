using GuanlanDesktop.Controls;
int checks = 0;
void Check(bool condition, string name) { if (!condition) throw new Exception(name); checks++; }
Check(ChartRangeSelection.Normalize(5981, -10, 99999) == (0, 5980), "refreshed range clamps to both data edges");
Check(ChartRangeSelection.Normalize(5981, 3000, 1000) == (3000, 3000), "stale inverted range becomes a valid single day");
Check(ChartRangeSelection.Normalize(0, 100, 200) == (0, 0), "empty refreshed range is safe");
var r = ChartRangeSelection.Resolve(5981, 1000, 2000, 99999, 1000, 0);
Check(r == (4980, 5980), "pan reaches last day, keeps span");
r = ChartRangeSelection.Resolve(5981, 1000, 2000, -99999, 1000, 0);
Check(r == (0, 1000), "pan reaches first day, keeps span");
Check(ChartRangeSelection.Resolve(5981, 1000, 2000, 0, 1000, 0) == (1000, 2000), "return pointer restores initial range");
Check(ChartRangeSelection.Resolve(5981, 1000, 2000, 99999, 1000, -1) == (2000,2000), "left edge cannot invert");
Check(ChartRangeSelection.Resolve(5981, 1000, 2000, -99999, 1000, 1) == (1000,1000), "right edge cannot invert");
Check(ChartRangeSelection.Resolve(1, 0, 0, 200, 1000, 0) == (0,0), "single day safe");
Check(ChartRangeSelection.Resolve(5981, 1000, 2000, double.NaN, 1000, 0) == (1000,2000), "invalid delta safe");
for (int count = 2; count < 80; count++)
for (int edge = -1; edge <= 1; edge++)
for (int delta = -200; delta <= 200; delta += 4)
{
    int left = count / 4, right = count * 3 / 4;
    r = ChartRangeSelection.Resolve(count, left, right, delta, 100, edge);
    Check(r.Left >= 0 && r.Right < count && r.Left <= r.Right, "bounded ordered range");
    if (edge == 0) Check(r.Right-r.Left == right-left, "pan preserves width");
}
Console.WriteLine($"{checks} range navigator checks passed");
Check(ChartRangeSelection.Navigate(5981, 1000, 2000, 0, "last") == (4980,5980), "End keeps window width");
Check(ChartRangeSelection.Navigate(5981, 1000, 2000, 0, "first") == (0,1000), "Home keeps window width");
Check(ChartRangeSelection.Navigate(5981, 1000, 2000, 0, "pageNext") == (2000,3000), "next page shares boundary day");
Check(ChartRangeSelection.Navigate(5981, 1000, 2000, 0, "pagePrevious") == (0,1000), "previous page");
Check(ChartRangeSelection.Navigate(5981, 2000, 2000, 0, "pageNext") == (2001,2001), "single day can navigate");
Check(ChartRangeSelection.Navigate(5981, 1000, 2000, -1, "last") == (2000,2000), "left handle End stops at right handle");
Check(ChartRangeSelection.Navigate(5981, 1000, 2000, 1, "first") == (1000,1000), "right handle Home stops at left handle");
Check(ChartRangeSelection.Navigate(0, 0, 0, 0, "last") == (0,0), "empty navigation safe");
foreach (string command in new[] { "previous", "next", "pagePrevious", "pageNext", "first", "last", "unknown" })
for (int count = 2; count <= 80; count++)
for (int edge = -1; edge <= 1; edge++)
{
    int left = count / 4, right = count * 3 / 4;
    r = ChartRangeSelection.Navigate(count, left, right, edge, command);
    Check(r.Left >= 0 && r.Right < count && r.Left <= r.Right, "keyboard bounded ordered range");
    if (edge == 0) Check(r.Right - r.Left == right - left, "keyboard pan preserves width");
}
Console.WriteLine($"PASS {checks} combined drag and keyboard checks");
