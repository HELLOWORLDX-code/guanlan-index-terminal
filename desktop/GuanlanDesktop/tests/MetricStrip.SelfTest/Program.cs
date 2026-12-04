using GuanlanDesktop.Controls;
int checks = 0;
void Check(bool value) { checks++; if (!value) throw new Exception($"Layout check {checks} failed"); }
Check(MetricStripLayout.Columns(1200, 0) == 0);
Check(MetricStripLayout.Columns(320, 7) == 1);
Check(MetricStripLayout.Columns(404, 7) == 2);
Check(MetricStripLayout.Columns(900, 7) == 4);
Check(MetricStripLayout.Columns(1100, 7) == 5);
Check(MetricStripLayout.Columns(1600, 7) == 6);
Check(MetricStripLayout.Columns(1600, 2) == 2);
foreach (double width in new[] { 0d, -1d, double.NaN, double.PositiveInfinity })
    Check(MetricStripLayout.Columns(width, 5) == 1);
Check(ChartSnapshotLayout.VisibleCells(false, true, true).SequenceEqual([0, 1, 2, 3, 5, 4]));
Check(ChartSnapshotLayout.VisibleCells(false, true, false).SequenceEqual([0, 1, 2, 3, 4]));
Check(ChartSnapshotLayout.VisibleCells(true, true, true).SequenceEqual([0, 1, 3, 4]));
Check(ChartSnapshotLayout.VisibleCells(false, true, false, false).SequenceEqual([0, 1, 2]));
Check(ChartSnapshotLayout.VisibleCells(false, true, true, false).SequenceEqual([0, 1, 2]));
Check(ChartSnapshotLayout.VisibleCells(true, true, false, false).SequenceEqual([0, 1]));
for (int count = 1; count <= 8; count++)
    for (int width = 200; width <= 2400; width += 10)
    {
        int columns = MetricStripLayout.Columns(width, count);
        Check(columns >= 1 && columns <= Math.Min(6, count));
        Check((width - 24 * (columns - 1)) / columns >= 190);
    }
Console.WriteLine($"PASS {checks} metric strip layout checks");
