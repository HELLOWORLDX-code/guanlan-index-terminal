namespace GuanlanDesktop.Models;

/// <summary>
/// A user-requested research item transcribed from the supplied screenshots.
/// It remains separate from the signed local catalog until an identity, variant,
/// source and licence admission is accepted. The desktop therefore never treats
/// the screenshot code as a canonical identity or a valuation input.
/// </summary>
public sealed record ScreenshotIndexResearchRequestRow(
    string DisplayName,
    string ScreenshotCodeHint,
    LocalCatalogEntry? VerifiedEntry)
{
    public bool CanOpenResearch => VerifiedEntry is not null;

    public string VerifiedCatalogText => VerifiedEntry is null
        ? "未映射受信目录"
        : $"{VerifiedEntry.DisplayName} · {VerifiedEntry.CanonicalId}";

    public string ResearchStateText => VerifiedEntry is null
        ? "身份 / 变种待核验"
        : $"{VerifiedEntry.MonitoringText} · {VerifiedEntry.ValuationText}";

    public string NextActionText => VerifiedEntry is null
        ? "核验官方身份、PR/TR 与许可后再登记"
        : "可查看本机研究详情；正式估值仍按独立门禁";

    public string AccessibleName => VerifiedEntry is null
        ? $"{DisplayName}。用户截图代码提示：{ScreenshotCodeHint}，未映射受信目录，需核验身份、变种和许可，不能展示估值。"
        : $"{DisplayName}。用户截图代码提示：{ScreenshotCodeHint}，已映射受信目录：{VerifiedCatalogText}。{ResearchStateText}。{NextActionText}。";

    public override string ToString() => AccessibleName;
}