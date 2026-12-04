using System.Text.Json;
using GuanlanDesktop.Controls;

int passed = 0;
void Check(bool ok, string label) { if (!ok) throw new Exception(label); passed++; Console.WriteLine("PASS " + label); }
JsonElement[] Read(string json) { using var doc = JsonDocument.Parse(json); return doc.RootElement.EnumerateArray().Select(x => x.Clone()).ToArray(); }
var levels = Read("[{\"label\":\"A\"},{\"label\":\"B\"},{\"label\":\"C\"},{\"label\":\"D\"},{\"label\":\"E\"}]");
var segments = Read("[{\"level\":\"A\"},{\"level\":\"C\"},{\"level\":\"A\"},{\"level\":\"E\"}]");
Check(ChartSegmentSelection.Match(segments, levels, 0).SequenceEqual([0,1,2,3]), "all retains every segment");
Check(ChartSegmentSelection.Match(segments, levels, 1).SequenceEqual([0,2]), "exact configured label");
Check(ChartSegmentSelection.Match(segments, levels, 3).SequenceEqual([1]), "fair band selection");
Check(ChartSegmentSelection.Match(segments, levels, 5).SequenceEqual([3]), "highest band selection");
Check(ChartSegmentSelection.Match(segments, levels, 2).Length == 0, "no match not invented");
Check(ChartSegmentSelection.Match(segments, levels, -1).Length == 0 && ChartSegmentSelection.Match(segments, levels, 6).Length == 0, "invalid ordinal fails closed");
Check(ChartSegmentSelection.Locate([0,2], -1, 0) == 2, "latest match");
Check(ChartSegmentSelection.Locate([0,2], 2, -1) == 0, "previous match");
Check(ChartSegmentSelection.Locate([0,2], 0, 1) == 2, "next match");
Check(ChartSegmentSelection.Locate([0,2], 2, 1) == -1, "no wrap after final match");
Check(ChartSegmentSelection.Locate([], -1, 0) == -1, "empty response");
Check(segments.Length == 4 && segments[1].GetProperty("level").GetString() == "C", "source segments untouched");
Console.WriteLine($"{passed} tests passed");
