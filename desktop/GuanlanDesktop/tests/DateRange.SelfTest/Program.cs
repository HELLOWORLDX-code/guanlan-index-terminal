using GuanlanDesktop.Services;
var today = new DateOnly(2026, 8, 30);
var expected = new DateOnly?[] { new(2026,7,30), new(2026,5,30), new(2026,2,28), new(2026,1,1),
    new(2025,8,30), new(2023,8,30), new(2021,8,30), new(2016,8,30), null };
var passed = 0;
void Check(bool value) { if (!value) throw new Exception("Date range mismatch"); passed++; }
Check(ResearchDateRange.Presets.Count == expected.Length);
for (var i=0; i<expected.Length; i++) Check(ResearchDateRange.Start(ResearchDateRange.Presets[i].Key,today)==expected[i]);
Check(ResearchDateRange.Start("1m", new(2024,3,31))==new DateOnly(2024,2,29));
Check(ResearchDateRange.Start("1y", new(2024,2,29))==new DateOnly(2023,2,28));
Check(ResearchDateRange.Start("ytd", new(2026,1,1))==new DateOnly(2026,1,1));
try { ResearchDateRange.Start("bad",today); throw new Exception("Accepted invalid range"); }
catch (ArgumentOutOfRangeException) { passed++; }
Console.WriteLine($"PASS {passed} date range checks");
