using GuanlanDesktop.Models;

namespace GuanlanDesktop.Services;

/// <summary>
/// Keeps the user's screenshot request separate from the trusted catalog. It
/// intentionally records only a display name and an unverified code hint; a
/// row can drill into research only when an explicit, reviewed mapping matches
/// the local signed catalog. No market, metric, score or provider value is
/// stored here.
/// </summary>
public static class ScreenshotIndexResearchRequests
{
    private sealed record RequestSeed(string DisplayName, string ScreenshotCodeHint, string? VerifiedCanonicalId = null);

    private static readonly RequestSeed[] Seeds =
    [
        new("国证地产", "SZ399393"), new("养老产业", "SZ399812"), new("证券公司", "SZ399975", "399975SZ"),
        new("中概互联50", "CSI H30533"), new("消费红利", "CSI H30094"), new("中证白酒", "SZ399997"),
        new("国证食品", "SZ399396"), new("中国互联", "CSI H11136"), new("全指可选", "SH000989"),
        new("主要消费", "SH000932"), new("中证医药", "SZ399989"), new("中证传媒", "SZ399971", "399971"),
        new("恒生科技", "HKHSTECH"), new("全指医药", "SH000991"), new("医药100", "SH000978"),
        new("标普价值", "SPACEVCP"), new("中证银行", "SZ399986", "399986SZ"), new("红利成长LV", "CSI931157"),
        new("红利低波", "CSI H30269", "H30269"), new("中证红利", "SH000922", "000922"), new("300价值", "SH000919", "000919CSI"),
        new("上证红利", "SH000015"), new("300红利LV", "CSI930740"), new("香港大盘", "HSFML25"),
        new("基本面50", "SH000925"), new("50AH优选", "SH000170"), new("国企指数", "HKSCEI"),
        new("央视50", "SZ399550"), new("标普红利", "CSPSADRP"), new("上证50", "SH000016", "000016SH"),
        new("恒生指数", "HKHSI"), new("上证180", "SH000010"), new("沪深300", "SH000300", "000300"),
        new("MSCI中国", "CSI716567"), new("标普质量", "SPCQVCP"), new("中证100", "SH000903"),
        new("德国DAX", "GDAXI"), new("深证红利", "SZ399324"), new("东证竞争", "CSI931142"),
        new("香港中小", "SPHCMSHP"), new("500低波", "CSI930782"), new("国证A指", "SZ399317"),
        new("中证煤炭", "SZ399998"), new("基本面60", "SZ399701"), new("新能源车", "SZ399417"),
        new("新经济", "HKHSSCNE"), new("基本面120", "SZ399702"), new("标普500", "SP500"),
        new("深证100", "SZ399330"), new("中证环保", "SH000827"), new("MSCI印度", "935600"),
        new("创业板", "SZ399006", "399006SZ"), new("TMT50", "SZ399610"), new("中证1000", "SH000852", "000852SH"),
        new("5G通讯", "CSI931079"), new("科技龙头", "CSI931087"), new("中证电子", "CSI930652"),
        new("全指信息", "SH000993"), new("中证军工", "SZ399967", "399967SZ"), new("科创50", "SH000688", "000688SH"),
    ];

    public static IReadOnlyList<ScreenshotIndexResearchRequestRow> Create(IReadOnlyCollection<LocalCatalogEntry> verifiedCatalog)
    {
        var byCanonicalId = verifiedCatalog.ToDictionary(entry => entry.CanonicalId, StringComparer.Ordinal);
        return Seeds.Select(seed => new ScreenshotIndexResearchRequestRow(
            seed.DisplayName,
            seed.ScreenshotCodeHint,
            seed.VerifiedCanonicalId is not null && byCanonicalId.TryGetValue(seed.VerifiedCanonicalId, out var entry) ? entry : null)).ToArray();
    }
}