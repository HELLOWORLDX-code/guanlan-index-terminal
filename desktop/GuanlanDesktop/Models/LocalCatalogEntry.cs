namespace GuanlanDesktop.Models;

/// <summary>
/// The intentionally limited projection that a verified local catalog may expose to the native shell.
/// It contains no market, valuation, strategy, backtest, AI, provider, receipt, or filesystem fields.
/// </summary>
public sealed record LocalCatalogEntry(
    string CanonicalId,
    string DisplayName,
    string Category,
    string MonitoringText,
    string ValuationText,
    string SourceText,
    string ReasonText,
    string MonitoringDateText = "—");
