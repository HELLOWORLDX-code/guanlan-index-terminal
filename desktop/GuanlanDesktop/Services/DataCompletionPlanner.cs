using GuanlanDesktop.Models;

namespace GuanlanDesktop.Services;

/// <summary>
/// Turns independently verified coverage gates into a per-index worklist.
/// The planner is deliberately value-free: it never receives prices, metric
/// values, scores, percentiles, product costs or constituent holdings.
/// </summary>
public static class DataCompletionPlanner
{
    private static readonly IReadOnlySet<string> FirstFiveCanonicalIds =
        new HashSet<string>(StringComparer.Ordinal)
        {
            "000300", "000905", "000922", "H30269", "399971",
        };

    // This is the approved, monitoring-only MVP20 cohort.  It is intentionally
    // local to the desktop worklist: selecting it never starts a task, opens a
    // source, or changes rollout authorization.  The cohort remains restricted
    // until the first-five same-date audit passes.
    private static readonly IReadOnlySet<string> Mvp20CandidateCanonicalIds =
        new HashSet<string>(StringComparer.Ordinal)
        {
            "000001", "000016", "000300", "000510", "000852", "000905", "399006", "000688",
            "000922", "H30269", "000803", "000841", "000908", "000909", "000910", "000912",
            "000915", "000950", "000969", "000972",
        };

    /// <summary>
    /// Produces a fixed-vocabulary monitoring summary for the data-center worklist.
    /// The UI never reflects arbitrary status text from a local file; unknown values are
    /// folded into a bounded restricted bucket.
    /// </summary>
    public static string BuildMonitoringSummary(IEnumerable<DataCompletionBrowseRow> rows)
    {
        ArgumentNullException.ThrowIfNull(rows);

        var counts = new Dictionary<string, int>(StringComparer.Ordinal)
        {
            ["已更新"] = 0,
            ["等待校验"] = 0,
            ["更新延迟"] = 0,
            ["数据异常"] = 0,
            ["未配置"] = 0,
            ["受限"] = 0,
        };
        foreach (var row in rows)
        {
            var bucket = row.MonitoringText switch
            {
                "已更新（监测）" => "已更新",
                "等待校验" => "等待校验",
                "更新延迟" => "更新延迟",
                "数据异常" => "数据异常",
                "未配置" => "未配置",
                _ => "受限",
            };
            counts[bucket]++;
        }

        var orderedBuckets = new[] { "已更新", "等待校验", "更新延迟", "数据异常", "未配置", "受限" };
        var parts = orderedBuckets
            .Where(bucket => counts[bucket] > 0)
            .Select(bucket => $"{bucket} {counts[bucket]:N0}");
        return $"当日监测：{string.Join("；", parts)}";
    }

    /// <summary>
    /// Gives the worklist a compact, value-free model-routing overview. It
    /// distinguishes a registered per-index model from later evidence gates.
    /// </summary>
    public static string BuildModelCoverageSummary(IEnumerable<DataCompletionBrowseRow> rows)
    {
        ArgumentNullException.ThrowIfNull(rows);
        var allRows = rows.ToArray();
        var prohibited = allRows.Count(row => string.Equals(row.ModelFamily, "身份禁配", StringComparison.Ordinal));
        var registered = allRows.Count(row => !string.Equals(row.ModelFamily, "身份禁配", StringComparison.Ordinal)
            && !string.Equals(row.ModelFamily, "待模型登记", StringComparison.Ordinal));
        var unregistered = allRows.Count(row => string.Equals(row.ModelFamily, "待模型登记", StringComparison.Ordinal));
        var modelCount = allRows
            .Where(row => !string.Equals(row.ModelFamily, "身份禁配", StringComparison.Ordinal)
                && !string.Equals(row.ModelFamily, "待模型登记", StringComparison.Ordinal))
            .Select(row => row.ModelFamily)
            .Distinct(StringComparer.Ordinal)
            .Count();
        var fieldReady = allRows.Count(row => row.MetricGateText.StartsWith("模型字段：已核验", StringComparison.Ordinal));
        var historyReady = allRows.Count(row => row.HistoryGateText.StartsWith("基础历史：已达", StringComparison.Ordinal));
        return $"自动模型：已登记 {registered:N0} 条 / {modelCount:N0} 类；待模型登记 {unregistered:N0} 条；身份禁配 {prohibited:N0} 条；字段口径已核验 {fieldReady:N0} 条；基础历史达到门槛 {historyReady:N0} 条。正式估值仍逐指数关闭。";
    }

    /// <summary>
    /// Filters the value-free worklist by a fixed local vocabulary. The desktop
    /// does not accept arbitrary search syntax or external status text here: a
    /// selected bucket only reorganizes evidence gaps that are already visible.
    /// </summary>
    public static IReadOnlyList<DataCompletionBrowseRow> Filter(
        IEnumerable<DataCompletionBrowseRow> rows,
        string scope)
    {
        ArgumentNullException.ThrowIfNull(rows);
        var allRows = rows.ToArray();
        return scope switch
        {
            "all" => allRows,
            "first-five-gate" => allRows.Where(row => IsFirstFiveAuditPending(row.FirstFiveAuditText)).ToArray(),
            "mvp20-candidate" => allRows.Where(row => Mvp20CandidateCanonicalIds.Contains(row.Entry.CanonicalId)).ToArray(),
            "monitoring" => allRows.Where(row => !string.Equals(row.MonitoringText, "已更新（监测）", StringComparison.Ordinal)).ToArray(),
            "fields" => allRows.Where(row => !row.MetricGateText.StartsWith("模型字段：已核验", StringComparison.Ordinal)).ToArray(),
            "history" => allRows.Where(row => !row.HistoryGateText.StartsWith("基础历史：已达", StringComparison.Ordinal)).ToArray(),
            "research-evidence" => allRows.Where(row => !string.Equals(row.ResearchEvidenceText, "产品/成分：已核验", StringComparison.Ordinal)).ToArray(),
            "prohibited" => allRows.Where(row => row.NextActionText.StartsWith("身份禁配", StringComparison.Ordinal)).ToArray(),
            _ => Array.Empty<DataCompletionBrowseRow>(),
        };
    }

    public static DataCompletionBrowseRow Create(
        LocalCatalogEntry entry,
        string researchCategory,
        AutomaticAssessmentPlan plan,
        bool productVerified,
        bool constituentVerified,
        int historicalPointCount,
        LocalMonitoringAuditResult? firstFiveAudit = null,
        IReadOnlySet<string>? admittedMetricCanonicalIds = null,
        string latestMonitoringTradeDate = "")
    {
        ArgumentException.ThrowIfNullOrWhiteSpace(researchCategory);
        var audit = firstFiveAudit ?? LocalMonitoringAuditResult.Unavailable();
        var isFirstFive = FirstFiveCanonicalIds.Contains(entry.CanonicalId);
        var auditPassedForCurrentMonitoring = MonitoringRolloutGate.HasCurrentPassedAudit(audit, latestMonitoringTradeDate);
        var auditGate = isFirstFive
            ? auditPassedForCurrentMonitoring
                ? "首批五审计：已通过（仅监测层）"
                : audit.State switch
                {
                    LocalMonitoringAuditState.Passed => "首批五审计：最近固定审计早于当前受信监测日期，按待审计处理",
                    LocalMonitoringAuditState.Failed => $"首批五审计：未通过（{audit.RouteCount}/5 路由、{audit.ReceiptCount}/5 回执）",
                    LocalMonitoringAuditState.Restricted => "首批五审计：记录受限，按未通过处理",
                    _ => "首批五审计：待生成，MVP20 保持受限",
                }
            : "首批五审计：不适用";
        var requiredMetrics = FormatRequiredMetrics(plan.RequiredMetrics);
        // Defence in depth: a caller may only pass the hash-verified admission
        // set, but a permanently prohibited identity must never be presented as
        // admitted even if an upstream caller is faulty or compromised.
        var hasAdmittedBasicMetricMonitoring =
            !IsPermanentlyProhibitedIdentity(entry.CanonicalId)
            && admittedMetricCanonicalIds?.Contains(entry.CanonicalId) == true;
        var monitoringAdmission = hasAdmittedBasicMetricMonitoring
            ? "基础指标监测：已准入（PE、PE_TTM、PB；仍待当日回执）"
            : "基础指标监测：待单独准入";
        var metricGate = plan.HasRequiredMetricCoverage
            ? $"模型字段：定义已核验（{requiredMetrics}）；{monitoringAdmission}"
            : string.Equals(plan.AssessmentState, "字段口径未验证", StringComparison.Ordinal)
                ? $"模型字段：已保留，待口径审计（{requiredMetrics}）；{monitoringAdmission}"
                : $"模型字段：待补齐（{requiredMetrics}）；{monitoringAdmission}";
        var historyGate = plan.HasRequiredHistoricalCoverage
            ? $"基础历史：已达 {historicalPointCount:N0} 点"
            : string.Equals(plan.AssessmentState, "历史数据陈旧", StringComparison.Ordinal)
                ? "基础历史：已过期，待刷新"
                : "基础历史：待补齐";
        var researchEvidence = productVerified && constituentVerified
            ? "产品/成分：已核验"
            : productVerified
                ? "产品已核验；成分待证据"
                : constituentVerified
                    ? "成分已核验；产品待证据"
                    : "产品/成分：待证据";
        var (nextAction, workPriority) = entry.CanonicalId.Contains("930903", StringComparison.Ordinal)
            ? ("身份禁配：不纳入监测、估值或补齐队列", 99)
            : isFirstFive && !auditPassedForCurrentMonitoring
                ? ("先完成首批五同批监测回执与审计；MVP20 不得提前启动", 0)
            : !string.Equals(entry.MonitoringText, "已更新（监测）", StringComparison.Ordinal)
                ? ("先完成受控收盘后监测与回执校验", 0)
            : !plan.IsModelRegistered
                ? ("先登记该身份的专属模型", 1)
                : !plan.HasRequiredMetricCoverage
                    ? (string.Equals(plan.AssessmentState, "字段口径未验证", StringComparison.Ordinal)
                        ? "核验已保留字段的来源、单位与 PR/TR 口径"
                        : hasAdmittedBasicMetricMonitoring
                            ? "等待已准入 PE、PE_TTM、PB 的同批回执，并补齐专属模型字段、单位与口径"
                            : "补齐专属模型所需字段、单位与口径", 2)
                    : !plan.HasRequiredHistoricalCoverage
                        ? (string.Equals(plan.AssessmentState, "历史数据陈旧", StringComparison.Ordinal)
                            ? "刷新同口径基础历史，并复核来源与日期"
                            : "补齐同口径历史样本", 3)
                        : !(productVerified && constituentVerified)
                            ? ("补齐代表产品与成分透视证据", 4)
                            : ("仍需来源、PIT 与独立验收；正式估值关闭", 5);
        return new DataCompletionBrowseRow(
            entry,
            researchCategory,
            plan.ModelFamily,
            plan.AssessmentRouteId,
            entry.MonitoringText,
            auditGate,
            metricGate,
            historyGate,
            researchEvidence,
            nextAction,
            workPriority);
    }

    private static string FormatRequiredMetrics(IReadOnlyList<string> requiredMetrics)
    {
        // The registry is hash-verified and its keys are bounded, but keep the
        // desktop vocabulary local and explicit so no file-provided text is
        // reflected blindly into the user-visible worklist.
        var labels = new Dictionary<string, string>(StringComparer.Ordinal)
        {
            ["PE"] = "PE",
            ["PB"] = "PB",
            ["PS"] = "PS",
            ["DY"] = "股息率 TTM",
            ["ROE"] = "ROE",
            ["盈利收益率"] = "盈利收益率",
            ["盈利周期"] = "盈利周期",
            ["分红持续性"] = "分红持续性",
            ["现金流"] = "现金流",
            ["低波因子有效性"] = "低波因子有效性",
            ["资本充足率"] = "资本充足率",
            ["业务结构"] = "业务结构",
            ["营收增长"] = "营收增长",
            ["研发特征"] = "研发特征",
            ["盈利稳定性"] = "盈利稳定性",
            ["盈利趋势"] = "盈利趋势",
            ["景气周期"] = "景气周期",
            ["产能周期"] = "产能周期",
            ["盈利变化"] = "盈利变化",
            ["盈利中枢"] = "盈利中枢",
            ["资本开支"] = "资本开支",
            ["商品周期"] = "商品周期",
            ["因子定义"] = "因子定义",
            ["调仓规则"] = "调仓规则",
            ["再平衡频率"] = "再平衡频率",
            ["点时数据"] = "点时数据",
            ["汇率"] = "汇率",
            ["市场口径"] = "市场口径",
            ["价格区间"] = "价格区间",
            ["供需"] = "供需",
            ["实际利率"] = "实际利率",
            ["库存"] = "库存",
            ["收益率"] = "收益率",
            ["久期"] = "久期",
            ["信用利差"] = "信用利差",
            ["期限结构"] = "期限结构",
            ["盈利覆盖"] = "盈利覆盖",
        };
        var result = requiredMetrics
            .Select(metric => labels.TryGetValue(metric, out var label) ? label : "未登记字段")
            .Distinct(StringComparer.Ordinal)
            .ToArray();
        return result.Length == 0 ? "未登记字段" : string.Join("、", result);
    }

    private static bool IsFirstFiveAuditPending(string value) =>
        value.StartsWith("首批五审计：未通过", StringComparison.Ordinal)
        || value.StartsWith("首批五审计：记录受限", StringComparison.Ordinal)
        || value.StartsWith("首批五审计：最近固定审计早于当前受信监测日期", StringComparison.Ordinal)
        || value.StartsWith("首批五审计：待生成", StringComparison.Ordinal);

    private static bool IsPermanentlyProhibitedIdentity(string canonicalId) =>
        canonicalId.Split('.', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries)
            .Any(segment => string.Equals(segment, "930903", StringComparison.Ordinal));
}
