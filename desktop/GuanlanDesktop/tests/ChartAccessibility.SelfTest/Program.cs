var sourcePath = Path.GetFullPath(Path.Combine(
    AppContext.BaseDirectory,
    "..", "..", "..", "..", "..",
    "Controls", "DailyResearchChart.Professional.cs"));
var source = File.ReadAllText(sourcePath);

var expectedAutomationIds = new[]
{
    "HistoryChartLegend",
    "LocateAvailableChartData",
    "LocatePreviousMatchingRegime",
    "LocateNextMatchingRegime",
    "LocatePreviousLowRegime",
    "LocateNextLowRegime",
    "LocatePreviousHighRegime",
    "LocateNextHighRegime",
    "ExportHistoryChartCsv",
    "ExportHistoryChartPng",
    "HistoryRangeYearToDate",
};

var missing = expectedAutomationIds
    .Where(id => !source.Contains($"\"{id}\"", StringComparison.Ordinal))
    .ToArray();
if (missing.Length != 0)
    throw new Exception("Missing stable chart automation IDs: " + string.Join(", ", missing));

if (!source.Contains("AutomationProperties.SetAutomationId(button, automationId)", StringComparison.Ordinal))
    throw new Exception("Chart command helper no longer binds the stable automation ID.");
if (!source.Contains("AutomationProperties.SetName(button, label)", StringComparison.Ordinal))
    throw new Exception("Chart command helper no longer binds the Chinese accessible name.");
if (!source.Contains("new[] { 1, 3, 6 }", StringComparison.Ordinal) ||
    !source.Contains("Command($\"HistoryRange{m}Months\"", StringComparison.Ordinal))
    throw new Exception("The 1/3/6-month quick ranges no longer expose stable automation IDs.");

Console.WriteLine($"PASS {expectedAutomationIds.Length + 3} chart accessibility contract checks");
