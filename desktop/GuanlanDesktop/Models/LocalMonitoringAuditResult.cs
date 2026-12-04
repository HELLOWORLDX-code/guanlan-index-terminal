namespace GuanlanDesktop.Models;

/// <summary>
/// A narrow local projection of the post-run first-five audit. It contains no prices,
/// provider response, receipt digest, error text, filesystem path, or credential material.
/// An audit pass is informational only and never opens formal valuation.
/// </summary>
public sealed record LocalMonitoringAuditResult(
    LocalMonitoringAuditState State,
    string StatusText,
    string TradeDate,
    int RouteCount,
    int ReceiptCount)
{
    public static LocalMonitoringAuditResult Unavailable() => new(
        LocalMonitoringAuditState.Unavailable,
        "首批五指数监测审计尚未生成；当前不展示更新结果。",
        string.Empty,
        0,
        0);

    public static LocalMonitoringAuditResult Restricted() => new(
        LocalMonitoringAuditState.Restricted,
        "首批五指数监测审计记录未通过完整性校验；监测结果保持受限。",
        string.Empty,
        0,
        0);

    public static LocalMonitoringAuditResult Passed(string tradeDate, int routeCount, int receiptCount) => new(
        LocalMonitoringAuditState.Passed,
        $"首批五指数监测审计已通过（{FormatDate(tradeDate)}，{routeCount}/5 路由、{receiptCount}/5 回执）；正式估值保持关闭。",
        tradeDate,
        routeCount,
        receiptCount);

    public static LocalMonitoringAuditResult Failed(string tradeDate, int routeCount, int receiptCount, string errorCode = "") => new(
        LocalMonitoringAuditState.Failed,
        $"首批五指数监测审计未通过（{FormatDate(tradeDate)}，审计路由 {routeCount}/5、回执 {receiptCount}/5）；原因：{FailureReasonText(errorCode)}。MVP20 及后续批次保持受限，正式估值保持关闭。",
        tradeDate,
        routeCount,
        receiptCount);

    /// <summary>
    /// The audit reader receives a machine-facing code from a bounded local envelope.
    /// It must never echo that code or any external text into the UI; only fixed Chinese
    /// explanations are allowed to cross the desktop display boundary.
    /// </summary>
    private static string FailureReasonText(string errorCode) => errorCode switch
    {
        "batch_not_found" => "未找到对应的计划批次",
        "batch_target_date_invalid" => "批次交易日不合法",
        "batch_not_clean_success" => "批次未完整成功，存在未完成或失败路线",
        "update_run_linkage_mismatch" => "批次运行账本与监测结果不一致",
        "update_run_linkage_invalid" => "批次运行账本与监测结果不一致",
        "formal_valuation_not_disabled" => "批次边界不符合仅监测要求",
        "first5_routes_invalid" => "首批五路线清单未通过完整性校验",
        "first5_routes_unavailable" => "首批五路线清单暂不可用",
        "first5_route_set_mismatch" => "首批五身份集合不匹配",
        "first5_receipt_or_identity_mismatch" => "来源回执、身份、日期或 PR 口径未形成闭环",
        "license_unverified" => "本机来源许可未通过核验",
        "license_evidence_unverified" => "本机来源许可未通过核验",
        "audit_database_unavailable" => "本机审计数据暂不可用",
        _ => "审计原因未登记，按受限处理",
    };

    private static string FormatDate(string compactDate) =>
        compactDate.Length == 8
            ? $"{compactDate[..4]}-{compactDate[4..6]}-{compactDate[6..]}"
            : "待校验";
}

public enum LocalMonitoringAuditState
{
    Unavailable,
    Restricted,
    Passed,
    Failed,
}
