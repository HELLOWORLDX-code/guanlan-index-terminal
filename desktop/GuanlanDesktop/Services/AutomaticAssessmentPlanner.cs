using System.Globalization;
using GuanlanDesktop.Models;

namespace GuanlanDesktop.Services;

/// <summary>
/// Resolves a conservative, category-aware valuation preparation plan for a
/// trusted catalogue identity. The planner consumes only hash-verified
/// coverage metadata, never metric values or a live database. Therefore it
/// can explain the correct model route without manufacturing a score.
/// </summary>
public static class AutomaticAssessmentPlanner
{
    // A retained history series must reach the signed coverage snapshot within
    // this bound. A long but abandoned series is not preparation-ready.
    private const int MaximumHistoricalLagDays = 14;
    private static readonly IReadOnlySet<string> PermanentlyRejectedCanonicalIds =
        new HashSet<string>(StringComparer.Ordinal)
        {
            "930903",
            "930903CSI",
            "930903SH",
            "CNCSI930903",
        };

    // This is a method catalogue, not a scoring engine. It tells the desktop
    // which evidence-combination will eventually be evaluated for each model
    // family, while the formal gate remains closed until all source, history,
    // definition and independent-acceptance requirements are met.
    private static readonly IReadOnlyDictionary<string, string> AssessmentMethodByKey =
        new Dictionary<string, string>(StringComparer.Ordinal)
        {
            ["broad"] = "PE/PB 历史分位 + 盈利收益率 + ROE 交叉校验",
            ["dividend-low-vol"] = "TTM 股息率历史分位 + 分红持续性 + 现金流校验",
            ["financial"] = "PB–ROE–股息率联动 + 资本充足率约束",
            ["comprehensive"] = "分部业务结构核验后，再做 PE/PB/ROE 交叉判断",
            ["healthcare"] = "PE/PB/PS + 营收增长 + 研发特征；亏损阶段禁用 PE 结论",
            ["consumer"] = "PE + ROE + 盈利稳定性 + 现金流交叉校验",
            ["growth-tech"] = "PS/PE + 营收增长 + 盈利趋势 + 景气周期校验",
            ["new-energy"] = "PE/PB + 产能周期 + 盈利变化交叉判断",
            ["cyclic-manufacturing"] = "PB + 盈利中枢 + 资本开支/商品周期校验",
            ["strategy-factor"] = "因子定义 + 调仓规则 + 再平衡频率 + 点时数据验证",
            ["overseas"] = "当地市场 PE/PB + 盈利周期 + 汇率与市场口径校验",
            ["commodity"] = "价格区间 + 供需 + 实际利率 + 库存；不使用 PE/PB",
            ["fixed-income"] = "收益率 + 久期 + 信用利差 + 期限结构；不使用 PE/PB",
            ["broad-csi300"] = "PE/PB 历史分位 + 盈利收益率 + ROE：沪深300口径同步校验",
            ["broad-csi500"] = "PE/PB 历史分位 + 盈利收益率 + ROE + 盈利周期：中证500独立周期门禁",
            ["dividend-csi-dividend"] = "DY_TTM 历史分位 + PE + 分红持续性 + 现金流：中证红利独立口径",
            ["dividend-csi-low-vol"] = "DY_TTM 历史分位 + PE + 低波因子有效性：红利低波独立因子门禁",
            ["media-csi"] = "PS 历史分位 + 营收增长 + 盈利覆盖：中证传媒不以 PE/PEG 强行定价",
        };

    // Exact representative-index routes carry the controlled definitions for
    // their valuation-position fields. A same-named field with a different
    // definition (for example forecast DY rather than DY_TTM) must not pass
    // the route's field gate merely because its unit is plausible.
    private static readonly IReadOnlyDictionary<string, IReadOnlyDictionary<string, string>> RequiredDefinitionIdsByExactRoute =
        new Dictionary<string, IReadOnlyDictionary<string, string>>(StringComparer.Ordinal)
        {
            ["broad-csi300"] = new Dictionary<string, string>(StringComparer.Ordinal)
            {
                ["PE"] = "pe_ttm", ["PB"] = "pb_mrq", ["盈利收益率"] = "earnings_yield_ttm", ["ROE"] = "roe_ttm",
            },
            ["broad-csi500"] = new Dictionary<string, string>(StringComparer.Ordinal)
            {
                ["PE"] = "pe_ttm", ["PB"] = "pb_mrq", ["盈利收益率"] = "earnings_yield_ttm", ["ROE"] = "roe_ttm", ["盈利周期"] = "earnings_cycle_v1",
            },
            ["dividend-csi-dividend"] = new Dictionary<string, string>(StringComparer.Ordinal)
            {
                ["DY"] = "dy_ttm", ["PE"] = "pe_ttm", ["分红持续性"] = "dividend_continuity_v1", ["现金流"] = "cash_flow_quality_v1",
            },
            ["dividend-csi-low-vol"] = new Dictionary<string, string>(StringComparer.Ordinal)
            {
                ["DY"] = "dy_ttm", ["PE"] = "pe_ttm", ["分红持续性"] = "dividend_continuity_v1", ["低波因子有效性"] = "low_vol_factor_validity_v1",
            },
            ["media-csi"] = new Dictionary<string, string>(StringComparer.Ordinal)
            {
                ["PS"] = "ps_ttm", ["营收增长"] = "revenue_growth_ttm", ["盈利覆盖"] = "profitability_coverage_v1", ["景气周期"] = "industry_cycle_v1",
            },
        };

    /// <summary>
    /// Returns the controlled definition identifier for a reviewed exact route
    /// and field.  It exposes definition metadata only, never a metric value,
    /// and lets presentation layers distinguish a populated field from a
    /// field whose definition does not satisfy the selected index model.
    /// </summary>
    public static bool TryGetRequiredDefinitionId(string assessmentRouteId, string metric, out string definitionId)
    {
        definitionId = string.Empty;
        return !string.IsNullOrWhiteSpace(assessmentRouteId)
            && !string.IsNullOrWhiteSpace(metric)
            && RequiredDefinitionIdsByExactRoute.TryGetValue(assessmentRouteId, out var definitions)
            && definitions.TryGetValue(metric, out definitionId!);
    }

    public static AutomaticAssessmentPlan Create(
        LocalCatalogEntry entry,
        IndexResearchProfile profile,
        string researchCategory,
        LocalMetricCoverageSnapshot metricCoverage,
        LocalHistoricalCoverageSnapshot historicalCoverage,
        DateOnly? snapshotAsOfDate = null)
    {
        ArgumentNullException.ThrowIfNull(entry);
        ArgumentNullException.ThrowIfNull(profile);

        if (PermanentlyRejectedCanonicalIds.Contains(entry.CanonicalId))
        {
            return new AutomaticAssessmentPlan(
                "身份禁配",
                "不适用：该身份永久禁配，不进入自动评估。",
                $"{AssessmentModelRegistry.UnregisteredModelVersion}+{AutomaticAssessmentEngine.PositionSemanticsVersion}",
                Array.Empty<string>(),
                0,
                "930903 及其受控变体不得作为中证红利的别名、替代或评估对象。",
                "自动评估状态：身份禁配。该标识仅保留为受限目录记录，不进入模型匹配、指标准备度或正式估值流程。",
                "身份禁配",
                ["930903 身份永久禁配", "正式估值门禁未关闭"],
                false,
                false,
                false,
                false)
            {
                RoutingBasis = "永久禁配",
                AssessmentRouteId = "prohibited-930903",
            };
        }

        var resolvedRule = ResolveRule(entry, researchCategory);
        var rule = resolvedRule.Rule;
        if (string.Equals(rule.ModelFamily, "待模型登记", StringComparison.Ordinal))
        {
            return new AutomaticAssessmentPlan(
                rule.ModelFamily,
                rule.AssessmentMethod,
                $"{AssessmentModelRegistry.UnregisteredModelVersion}+{AutomaticAssessmentEngine.PositionSemanticsVersion}",
                rule.RequiredMetrics,
                rule.MinimumHistoryPoints,
                rule.Guardrail,
                "自动评估状态：待模型登记。该指数尚未完成可审计的类别与口径映射，因此不会套用宽基或其他通用估值模型；正式估值保持关闭。",
                "待模型登记",
                ["缺少经核验的模型归类", "正式估值门禁未关闭"],
                false,
                false,
                false,
                false)
            {
                RoutingBasis = resolvedRule.RoutingBasis,
                AssessmentRouteId = rule.Key,
                EvaluationComponents = rule.Components,
            };
        }
        var metricEntry = metricCoverage.IsVerified
            && metricCoverage.Entries.TryGetValue(entry.CanonicalId, out var coveredEntry)
            ? coveredEntry
            : null;
        var hasMetricEntry = metricEntry is not null;
        var availableMetrics = metricEntry?.FieldNames.ToHashSet(StringComparer.OrdinalIgnoreCase)
            ?? new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        var hasDefinitionEvidence = metricEntry?.HasVerifiedDefinitionEvidence == true;
        var missingMetrics = rule.RequiredMetrics
            .Where(metric => !availableMetrics.Contains(metric))
            .ToArray();
        var missingDefinitions = RequiredDefinitionIdsByExactRoute.TryGetValue(rule.Key, out var expectedDefinitions)
            ? expectedDefinitions
                .Where(expected => metricEntry is null
                    || !metricEntry.FieldEvidenceByName.TryGetValue(expected.Key, out var observed)
                    || !string.Equals(observed.DefinitionId, expected.Value, StringComparison.Ordinal))
                .Select(expected => $"{expected.Key}（需 {expected.Value}）")
                .ToArray()
            : Array.Empty<string>();
        var historyEntry = historicalCoverage.IsVerified
            && historicalCoverage.Entries.TryGetValue(entry.CanonicalId, out var coveredHistory)
            ? coveredHistory
            : null;
        var pointCount = historyEntry?.PointCount ?? 0;
        var historyHasMinimumPoints = pointCount >= rule.MinimumHistoryPoints;
        var coverageAsOfDate = snapshotAsOfDate ?? historicalCoverage.SnapshotAsOfDate;
        var historyFresh = historyEntry is not null
            && (!coverageAsOfDate.HasValue || IsHistoryFresh(historyEntry.EndDate, coverageAsOfDate.Value));
        var historyReady = historyHasMinimumPoints && historyFresh;
        var hasRequiredMetricCoverage = hasDefinitionEvidence
            && missingMetrics.Length == 0
            && missingDefinitions.Length == 0;
        var hasRequiredHistoricalCoverage = historicalCoverage.IsVerified && historyReady;
        var metricText = !metricCoverage.IsVerified
            ? "基础字段覆盖未通过完整性校验"
            : !hasMetricEntry
                ? "该指数尚无经校验的基础字段覆盖"
            : !hasDefinitionEvidence
                ? "字段名已保留，但定义、单位、PR/TR 与来源回执未通过校验"
            : missingDefinitions.Length > 0
                ? $"字段定义待匹配：{string.Join("、", missingDefinitions)}"
            : missingMetrics.Length == 0
            ? $"基础字段已保留：{string.Join("、", rule.RequiredMetrics)}"
            : $"待补基础字段：{string.Join("、", missingMetrics)}";
        var historyText = !historyHasMinimumPoints
            ? $"基础历史不足：{pointCount:N0}/{rule.MinimumHistoryPoints:N0} 个点位"
            : !historyFresh
            ? $"基础历史已过期：截至 {FormatHistoryDate(historyEntry!.EndDate)}，需在覆盖基准日前 {MaximumHistoricalLagDays} 天内刷新"
                : $"基础历史已保留：{pointCount:N0} 个点位";
        var blockers = new List<string>();
        if (!metricCoverage.IsVerified)
        {
            blockers.Add("基础字段覆盖未通过完整性校验");
        }
        else if (!hasMetricEntry)
        {
            blockers.Add("该指数尚无经校验的基础字段覆盖");
        }
        else if (!hasDefinitionEvidence)
        {
            blockers.Add("基础字段定义、单位、PR/TR 与来源回执未通过校验");
        }
        else if (missingDefinitions.Length > 0)
        {
            blockers.Add($"基础字段定义未匹配：{string.Join("、", missingDefinitions)}");
        }
        else if (missingMetrics.Length > 0)
        {
            blockers.Add($"缺少基础字段：{string.Join("、", missingMetrics)}");
        }
        if (!historicalCoverage.IsVerified)
        {
            blockers.Add("历史覆盖未通过完整性校验");
        }
        else if (!historyHasMinimumPoints)
        {
            blockers.Add($"历史样本不足：{pointCount:N0}/{rule.MinimumHistoryPoints:N0}");
        }
        else if (!historyFresh)
        {
            blockers.Add($"历史覆盖已过期：截至 {FormatHistoryDate(historyEntry!.EndDate)}，需刷新后再评估");
        }
        if (!profile.FormalValuationEnabled)
        {
            blockers.Add("正式估值门禁未关闭");
        }
        var assessmentState = blockers.Any(gate => gate.StartsWith("基础字段定义", StringComparison.Ordinal))
            ? "字段口径未验证"
            : blockers.Any(gate => gate.StartsWith("缺少基础字段", StringComparison.Ordinal)
                || gate.StartsWith("基础字段覆盖", StringComparison.Ordinal))
            ? "缺基础字段"
            : blockers.Any(gate => gate.StartsWith("历史覆盖已过期", StringComparison.Ordinal))
                ? "历史数据陈旧"
                : blockers.Any(gate => gate.StartsWith("历史", StringComparison.Ordinal))
                    ? "历史样本不足"
                    : "正式门禁待关闭";
        var readiness = $"自动评估状态：{assessmentState}。自动方案：{rule.ModelFamily}。{metricText}；{historyText}。"
            + " 来源许可、字段口径、PR/TR、PIT 与模型验证尚未全部闭环，正式估值仍关闭。";

        return new AutomaticAssessmentPlan(
            rule.ModelFamily,
            rule.AssessmentMethod,
            $"{AssessmentModelRegistry.ModelVersion}+{AutomaticAssessmentEngine.PositionSemanticsVersion}",
            rule.RequiredMetrics,
            rule.MinimumHistoryPoints,
            rule.Guardrail,
            readiness,
            assessmentState,
            blockers,
            true,
            hasRequiredMetricCoverage,
            hasRequiredHistoricalCoverage,
            false)
        {
            RoutingBasis = resolvedRule.RoutingBasis,
            AssessmentRouteId = rule.Key,
            EvaluationComponents = rule.Components,
        };
    }

    private static bool IsHistoryFresh(string endDate, DateOnly snapshotAsOfDate)
    {
        return DateOnly.TryParseExact(endDate, "yyyyMMdd", CultureInfo.InvariantCulture, DateTimeStyles.None, out var parsed)
            && parsed <= snapshotAsOfDate
            && parsed >= snapshotAsOfDate.AddDays(-MaximumHistoricalLagDays);
    }

    private static string FormatHistoryDate(string value) =>
        DateOnly.TryParseExact(value, "yyyyMMdd", CultureInfo.InvariantCulture, DateTimeStyles.None, out var parsed)
            ? parsed.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture)
            : "未知日期";

    private static ResolvedAssessmentRule ResolveRule(LocalCatalogEntry entry, string researchCategory)
    {
        if (AssessmentRoutingPolicy.TryResolveExact(entry.CanonicalId, out var exactKey))
        {
            return new ResolvedAssessmentRule(RuleFromRegistry(exactKey), "精确指数配置");
        }

        if (AssessmentRoutingPolicy.TryResolveCategory(entry.Category, out var catalogueKey))
        {
            return new ResolvedAssessmentRule(RuleFromRegistry(catalogueKey), "受控目录分类");
        }

        // ResolveCategory only refines a verified generic category through the
        // code-owned ExactIndustryCategories / IndustryRules taxonomy.  Keep the
        // distinction visible so operators can audit why this route was chosen.
        if (!string.Equals(entry.Category, researchCategory, StringComparison.Ordinal)
            && AssessmentRoutingPolicy.TryResolveCategory(researchCategory, out var taxonomyKey))
        {
            return new ResolvedAssessmentRule(RuleFromRegistry(taxonomyKey), "已核验名称分类");
        }

        return new ResolvedAssessmentRule(UnregisteredRule(), "未登记");
    }

    private static AssessmentRule RuleFromRegistry(string key) =>
        AssessmentModelRegistry.TryResolve(key, out var definition)
        && AssessmentMethodByKey.TryGetValue(key, out var method)
            ? new AssessmentRule(
                definition.Key,
                definition.ModelFamily,
                definition.RequiredMetrics,
                definition.MinimumHistoryPoints,
                definition.Guardrail,
                method,
                definition.EvaluationComponents)
            : UnregisteredRule();

    private static AssessmentRule UnregisteredRule() =>
        new("unregistered", "待模型登记", Array.Empty<string>(), 0,
            "本地模型登记册未通过完整性校验，或该身份尚未形成可审计的类别与指标口径映射；禁止回退套用宽基或其他通用估值模型。",
            "待方法登记：不允许回退套用通用估值公式。",
            Array.Empty<AssessmentComponent>());

    private sealed record AssessmentRule(
        string Key,
        string ModelFamily,
        IReadOnlyList<string> RequiredMetrics,
        int MinimumHistoryPoints,
        string Guardrail,
        string AssessmentMethod,
        IReadOnlyList<AssessmentComponent> Components);

    private sealed record ResolvedAssessmentRule(AssessmentRule Rule, string RoutingBasis);
}
