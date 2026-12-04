namespace GuanlanDesktop.Models;

/// <summary>
/// A code-owned description of which research model may be considered for a verified identity.
/// It intentionally carries no value, percentile, score, signal, or investment conclusion.
/// </summary>
public sealed record IndexResearchProfile(
    string ModelName,
    string MetricScope,
    string GateText,
    bool FormalValuationEnabled)
{
    public string FormalValuationText => FormalValuationEnabled ? "正式估值已开放" : "正式估值未开放";
}

public static class IndexResearchProfileCatalog
{
    private static readonly IReadOnlyDictionary<string, IndexResearchProfile> Profiles =
        new Dictionary<string, IndexResearchProfile>(StringComparer.Ordinal)
        {
            ["000300"] = new("宽基模型", "PE/PB 历史分位与盈利收益率", "来源、口径、历史样本和模型回测尚未同时闭环。", false),
            ["000905"] = new("宽基模型", "PE/PB、盈利周期与收益率", "盈利周期、历史样本与异常降级规则尚待验证。", false),
            ["000922"] = new("红利模型", "股息率 TTM、PE 与分红持续性", "股息口径、PR/TR 与分红日期尚待冻结。", false),
            ["H30269"] = new("红利低波模型", "股息率 TTM 与低波因子有效性", "低波因子、历史口径与来源审计尚待验证。", false),
            ["399971"] = new("行业成长模型", "PS、营收增长与盈利覆盖", "行业定义、盈利覆盖和历史样本尚待验证。", false),
        };

    private static readonly IReadOnlyDictionary<string, IndexResearchProfile> CategoryProfiles =
        new Dictionary<string, IndexResearchProfile>(StringComparer.Ordinal)
        {
            ["宽基指数"] = new("宽基模型", "PE/PB 历史分位与盈利收益率", "来源、口径、历史样本和模型回测尚未同时闭环。", false),
            ["红利价值"] = new("红利/低波模型", "股息率 TTM、PE 与分红持续性", "股息口径、PR/TR、低波因子和历史样本尚待验证。", false),
            ["行业指数"] = new("行业模型", "PB/ROE、PE/PS 与盈利周期", "行业分类、适用指标、来源口径和历史样本尚待冻结。", false),
            ["金融行业"] = new("金融模型", "PB、ROE 与股息率 TTM", "金融行业的资本约束、口径、来源日期和历史样本尚待冻结。", false),
            ["综合企业"] = new("综合企业模型", "PE、PB、ROE 与业务结构", "综合企业须先冻结主营构成、并表边界、盈利口径和历史样本；不以单一指标直接判定估值。", false),
            ["消费行业"] = new("消费模型", "PE、ROE 与盈利稳定性", "消费行业的盈利口径、来源日期和历史样本尚待冻结。", false),
            ["医药行业"] = new("医药模型", "PE/PB/PS、营收增长与研发特征", "亏损创新企业不强制使用 PE；来源口径和历史样本尚待冻结。", false),
            ["科技与传媒"] = new("科技/传媒模型", "PE/PEG/PS、营收增长与景气周期", "成长指标、周期口径和历史样本尚待冻结。", false),
            ["新能源"] = new("新能源模型", "PE/PB、产能周期与盈利变化", "产能周期、盈利口径和历史样本尚待冻结。", false),
            ["周期与制造"] = new("周期/制造模型", "PB、盈利中枢、ROE 与资本开支", "低 PE 不自动表示低估；周期位置和历史样本尚待冻结。", false),
            ["成长与主题"] = new("成长/主题模型", "PS、营收增长与盈利趋势", "主题定义、盈利覆盖、历史样本和模型规则尚待验证。", false),
            ["价值与策略"] = new("策略/因子模型", "因子定义、再平衡口径与历史表现", "因子定义、调仓规则、点时数据和历史样本尚待验证。", false),
            ["海外市场"] = new("海外市场模型", "PE/PB、盈利周期、汇率与市场口径", "币种、市场口径、来源许可和历史样本尚待冻结。", false),
            ["商品"] = new("商品模型", "价格区间、供需与实际利率", "商品不套用股票 PE 模型；来源口径和历史样本尚待冻结。", false),
            ["债券与现金"] = new("固收/现金模型", "收益率、久期、信用利差与期限结构", "固收指标、期限口径和历史样本尚待冻结。", false),
        };

    /// <summary>
    /// Uses an explicit first-five profile when one exists; otherwise it maps only a verified
    /// catalog category to a conservative model family. Every profile remains formal-disabled.
    /// </summary>
    public static IndexResearchProfile For(string canonicalId, string? category = null) =>
        Profiles.TryGetValue(canonicalId, out var profile)
            ? profile
            : category is not null && CategoryProfiles.TryGetValue(category, out var categoryProfile)
                ? categoryProfile
                : new IndexResearchProfile("待模型确认", "来源、口径与历史样本待验证", "尚未形成可审计的模型归类，不展示正式估值。", false);
}
