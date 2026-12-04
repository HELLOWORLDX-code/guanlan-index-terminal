using GuanlanDesktop.Models;

namespace GuanlanDesktop.Services;

/// <summary>
/// Refines only the verified generic industry catalog label into a conservative research
/// category using code-owned Chinese name tokens. The original signed category is retained;
/// unmatched identities remain 行业指数. This routes models only and does not create data,
/// values, source claims, recommendations, or a constituent classification.
/// </summary>
public static class VerifiedCatalogResearchTaxonomy
{
    // These entries either have verified generic "industry index" labels or a
    // signed broad category that conflicts with their unambiguous identity.
    // Keeping the mapping code-owned makes each exceptional model route
    // reviewable and prevents a future display-name change from silently
    // assigning a different formula.
    private static readonly IReadOnlyDictionary<string, string> ExactResearchCategories =
        new Dictionary<string, string>(StringComparer.Ordinal)
        {
            ["000911CSI"] = "消费行业",
            ["000931CSI"] = "消费行业",
            ["399808SZ"] = "价值与策略",
            ["399976SZ"] = "成长与主题",
            ["930691CSI"] = "医药行业",
            ["930692CSI"] = "周期与制造",
            ["H11030CSI"] = "消费行业",
            ["H11045CSI"] = "消费行业",
            ["H11050CSI"] = "综合企业",
            ["H30017CSI"] = "消费行业",
            ["H30023CSI"] = "金融行业",
            ["H30037CSI"] = "消费行业",
            ["H30038CSI"] = "科技与传媒",
            ["H30039CSI"] = "周期与制造",
            ["H30040CSI"] = "消费行业",
            ["H30041CSI"] = "消费行业",
            ["H30046CSI"] = "消费行业",
            ["H30047CSI"] = "周期与制造",
            ["H30048CSI"] = "消费行业",
            ["H30049CSI"] = "周期与制造",
            ["H30050CSI"] = "消费行业",
            ["H30051CSI"] = "消费行业",
            ["H30052CSI"] = "周期与制造",
            ["H30053CSI"] = "周期与制造",
            ["H30055CSI"] = "周期与制造",
            ["H30056CSI"] = "周期与制造",
            ["H30057CSI"] = "周期与制造",
            ["H30061CSI"] = "周期与制造",
            ["H30062CSI"] = "周期与制造",
            ["H30065CSI"] = "周期与制造",
            ["H30067CSI"] = "科技与传媒",
            ["H30251CSI"] = "周期与制造",
            ["930696CSI"] = "消费行业",
            ["931079CSI"] = "科技与传媒",
            ["H30015CSI"] = "周期与制造",
            ["H30035CSI"] = "金融行业",
            ["H30256CSI"] = "金融行业",
        };

    private static readonly (string Category, string[] Tokens)[] IndustryRules =
    [
        ("金融行业", ["银行", "金融", "证券", "保险", "非银"]),
        ("医药行业", ["医药", "医疗", "生物", "中药", "制药"]),
        ("新能源", ["新能源", "新能", "光伏", "电力设备", "储能", "风电", "锂电", "环保"]),
        ("科技与传媒", ["信息", "通信", "电信", "传媒", "电子", "计算机", "硬件", "软件", "半导体", "互联网", "数字"]),
        ("消费行业", ["消费", "食品", "饮料", "白酒", "中证酒", "零售", "商业", "耐用", "纺织", "服装", "家用", "家电", "农牧", "渔", "文体"]),
        ("周期与制造", ["能源", "材料", "工业", "运输", "交运", "公用", "化工", "煤炭", "有色", "机械", "建筑", "钢铁", "地产", "汽车", "电力", "原材料"]),
    ];

    public static string ResolveCategory(LocalCatalogEntry entry)
    {
        ArgumentNullException.ThrowIfNull(entry);
        if (ExactResearchCategories.TryGetValue(entry.CanonicalId, out var exactCategory))
        {
            return exactCategory;
        }

        if (string.Equals(entry.Category, "成长指数", StringComparison.Ordinal)
            || string.Equals(entry.Category, "主题指数", StringComparison.Ordinal))
        {
            return "成长与主题";
        }

        if (!string.Equals(entry.Category, "行业指数", StringComparison.Ordinal))
        {
            return entry.Category;
        }

        foreach (var rule in IndustryRules)
        {
            if (rule.Tokens.Any(token => entry.DisplayName.Contains(token, StringComparison.CurrentCulture)))
            {
                return rule.Category;
            }
        }

        return entry.Category;
    }
}
