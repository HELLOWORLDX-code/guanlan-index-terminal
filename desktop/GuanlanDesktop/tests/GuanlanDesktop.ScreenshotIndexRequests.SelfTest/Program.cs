using GuanlanDesktop.Models;
using GuanlanDesktop.Services;

var empty = ScreenshotIndexResearchRequests.Create([]);
Assert(empty.Count == 60, "the screenshot request collection preserves all 60 supplied entries");
Assert(empty.All(row => !row.CanOpenResearch), "unverified screenshot entries cannot open research or valuation");
Assert(empty.All(row => !row.AccessibleName.Contains("930903", StringComparison.Ordinal)), "prohibited 930903 is absent from the request collection");

var catalog = new[]
{
    new LocalCatalogEntry("000300", "沪深300", "宽基指数", "已更新（监测）", "正式估值：未开放", "来源待核验", "历史待审计"),
    new LocalCatalogEntry("399975SZ", "证券公司", "行业指数", "等待校验", "正式估值：未开放", "来源待核验", "字段待审计"),
    new LocalCatalogEntry("930903", "禁止样本", "受限", "受限", "正式估值：未开放", "受限", "身份禁配"),
};
var rows = ScreenshotIndexResearchRequests.Create(catalog);
Assert(rows.Count(row => row.CanOpenResearch) == 2, "only explicit reviewed mappings can open a trusted detail");
Assert(rows.Single(row => row.DisplayName == "沪深300").VerifiedCatalogText.Contains("000300", StringComparison.Ordinal), "沪深300 uses its verified local identity");
Assert(rows.Single(row => row.DisplayName == "国证地产").ResearchStateText == "身份 / 变种待核验", "unmapped entries remain restricted");
Console.WriteLine("PASS: Screenshot research request collection is complete and fail-closed.");

static void Assert(bool condition, string description)
{
    if (!condition) throw new InvalidOperationException(description);
    Console.WriteLine($"PASS: {description}");
}