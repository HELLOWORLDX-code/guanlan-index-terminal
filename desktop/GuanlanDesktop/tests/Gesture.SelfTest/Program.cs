using GuanlanDesktop.Controls;
int passed = 0;
void Check(bool ok, string label) { if (!ok) throw new Exception(label); passed++; Console.WriteLine("PASS " + label); }
double[] days = Enumerable.Range(0, 1001).Select(i => (double)i).ToArray();
var gesture = new ChartViewportGesture(days, 100, 200, 1000, .25);
Check(gesture.Resolve(1, 0) == (100, 200), "identity gesture");
Check(gesture.Resolve(2, 0) == (113, 163), "pinch anchors at quarter, not midpoint");
Check(gesture.Resolve(1, 100) == (90, 190), "right drag reveals earlier dates");
Check(gesture.Resolve(1, -100) == (110, 210), "left drag reveals later dates");
Check(gesture.Resolve(2, 100) == (108, 158), "combined pinch and pan");
Check(gesture.Resolve(.01, 0) == (0, 1000), "zoom out clamps to full history");
Check(gesture.Resolve(1, 1e9) == (0, 100), "left boundary preserves span");
Check(gesture.Resolve(1, -1e9) == (900, 1000), "right boundary preserves span");
Check(gesture.Resolve(1, 1) == (100, 200), "subpixel movement initially rounds");
for (int i = 1; i <= 100; i++) gesture.Resolve(1, i);
Check(gesture.Resolve(1, 100) == (90, 190), "small deltas accumulate from gesture start");
Check(gesture.Resolve(2, 0) == gesture.Resolve(2, 0), "no repeated frame drift");
foreach (double invalid in new[] { 0d, -1d, double.NaN, double.PositiveInfinity })
    Check(gesture.Resolve(invalid, 0) == (100, 200), "invalid scale rejected");
Check(gesture.Resolve(1, double.NaN) == (100, 200), "invalid translation rejected");
var narrow = gesture.Resolve(1e9, 0);
Check(narrow.Right - narrow.Left == 1, "minimum two daily rows");
Check(new ChartViewportGesture([1], 0, 0, 100, .5).Resolve(2, 10) == (0, 0), "single day stable");
var calendar = new ChartViewportGesture([0, 1, 4, 5, 6, 7, 8, 11, 12], 2, 6, 400, .5);
Check(calendar.Resolve(2, 0) == (3, 5), "calendar axis zoom respects actual dates");
Check(calendar.Resolve(1, 200) == (1, 4), "calendar axis pan crosses weekend without fake rows");
var original = days.ToArray();
for (int i = 1; i <= 500; i++)
{
    var range = gesture.Resolve(i / 31.0, (i - 250) * 3);
    if (range.Left < 0 || range.Right >= days.Length || range.Left >= range.Right) throw new Exception("range escaped data");
}
Check(days.SequenceEqual(original), "500 gesture frames retain full source rows");
foreach (double[] bad in new[] { Array.Empty<double>(), new[] {1d,1d}, new[] {2d,1d}, new[] {double.NaN} })
{
    try { new ChartViewportGesture(bad, 0, Math.Max(0,bad.Length-1), 100, .5); throw new Exception("invalid axis accepted"); }
    catch (ArgumentException) { passed++; }
}
Console.WriteLine($"{passed} gesture checks passed");
// Wheel zoom on a calendar axis must anchor in date space across long closures.
var holiday = new ChartViewportGesture([0, 1, 2, 3, 4, 14, 15, 16, 17, 18, 19], 0, 10, 1000, .25);
Check(holiday.Resolve(1 / .72, 0, 5) == (1, 6), "wheel anchor spans long holiday in date space");
Check(holiday.Resolve(1e6, 0, 5) == (3, 7), "wheel retains five real daily rows");
Check(new ChartViewportGesture([0, 3, 4], 0, 2, 100, .5).Resolve(2, 0, 5) == (0, 2), "short history stays within available rows");
Check(holiday.Resolve(.72, 0, 5) == (0, 10), "calendar wheel zoom out restores full range");
Console.WriteLine($"{passed} total gesture and wheel checks passed");
var holidayDrag = new ChartViewportGesture([0, 1, 2, 3, 4, 14, 15, 16, 17, 18, 19], 0, 6, 1000, .25);
Check(holidayDrag.Resolve(1, -200) == (3, 9), "mouse drag uses calendar span across long closure");
Check(holidayDrag.Resolve(1, -400) == (4, 10), "mouse drag clamps at final calendar date");
for (int i = 0; i <= 200; i++) holidayDrag.Resolve(1, -i);
Check(holidayDrag.Resolve(1, -200) == (3, 9), "slow mouse deltas do not accumulate rounding drift");
Check(holidayDrag.Resolve(1, 0) == (0, 6), "returning pointer to origin restores viewport");
Check(holidayDrag.Resolve(1, 10000) == (0, 6), "mouse drag clamps at first date");
Console.WriteLine($"{passed} total viewport checks passed");
var single = new ChartViewportGesture(days, 500, 500, 1000, .5);
Check(single.Resolve(1, 0) == (500, 500), "intentional single-day selection remains at rest");
Check(single.Resolve(2, 0) == (500, 500), "zoom in does not widen a single-day selection");
Check(single.Resolve(.72, 0, 5) == (498, 502), "wheel zoom out recovers five rows from single day");
Check(single.Resolve(.72, 0).Right > single.Resolve(.72, 0).Left, "touch zoom out recovers from single day");
Check(single.Resolve(.00001, 0, 5) == (0, 1000), "single-day cumulative zoom can recover full history");
foreach (int index in new[] { 0, 1, 500, 999, 1000 })
foreach (double pointer in new[] { 0d, .25, .5, .75, 1d })
{
    var view = new ChartViewportGesture(days, index, index, 1000, pointer).Resolve(.72, 0, 5);
    Check(view.Left <= index && view.Right >= index && view.Right - view.Left == 4
        && view.Left >= 0 && view.Right < days.Length, "single-day recovery retains anchor at edges");
}
var oneHoliday = new ChartViewportGesture([0, 1, 4, 14, 15, 16, 17], 3, 3, 1000, .5);
var recovered = oneHoliday.Resolve(.72, 0, 5);
Check(recovered == (1, 5), "calendar single-day recovery uses actual neighbouring rows");
var twoRows = new ChartViewportGesture([0, 10], 1, 1, 1000, 1);
Check(twoRows.Resolve(.72, 0, 5) == (0, 1), "two-row history recovers without out-of-range rows");
Console.WriteLine($"{passed} total viewport and single-day recovery checks passed");
var context = new ChartGestureContext(10, false, 1000);
Check(context.Matches(10, false, 1000), "unchanged gesture coordinate space accepted");
Check(!context.Matches(11, false, 1000), "new query invalidates old gesture even at equal row count");
Check(!context.Matches(10, true, 1000), "calendar axis toggle invalidates trading-axis gesture");
Check(!context.Matches(10, false, 999), "resize invalidates old gesture width");
foreach (double invalidWidth in new[] { 0d, -1d, double.NaN, double.PositiveInfinity, double.NegativeInfinity })
{
    Check(!context.Matches(10, false, invalidWidth), "invalid current width rejected");
    Check(!new ChartGestureContext(10, false, invalidWidth).Matches(10, false, invalidWidth), "invalid captured width rejected");
}
Check(!default(ChartGestureContext).Matches(0, false, 0), "uninitialized gesture context rejected");
var restarted = new ChartGestureContext(11, true, 600);
Check(restarted.Matches(11, true, 600), "new gesture can start after coordinate changes");
Console.WriteLine($"{passed} total gesture checks passed");
