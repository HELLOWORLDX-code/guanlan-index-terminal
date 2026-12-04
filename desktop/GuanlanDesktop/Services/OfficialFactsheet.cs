using System.Security.Cryptography;
using System.Text.Json;

namespace GuanlanDesktop.Services;

/// <summary>A manually reviewed, dated official document. Never a daily/PIT feed.</summary>
internal sealed record OfficialFactsheet(JsonElement Data)
{
    internal const string ProfileHash = "CC4AC2972A2D746DDDFED6886D21BD0FFD06941BAC825FA826C9BFF16A9952BA";
    internal const string PdfHash = "9FE2B2E975C954EC40FAEBC681408AB39CF2E5E17955050B013BBA448EF087A8";
    internal const string DividendHash = "5F9CFBC8195BF2A7614567093139DF8D98A51875877E6F63D9CAAD850BE2213F";
    internal const string DirectoryPath = @"E:\观澜指数估值软件\guanlan\data\official_factsheets\000300-20260731";
    private sealed record FactsheetSpec(string Code, string Directory, string ProfileHash, string PdfHash, string? DividendHash = null);
    private static readonly IReadOnlyDictionary<string, FactsheetSpec> Specs = new Dictionary<string, FactsheetSpec>(StringComparer.Ordinal)
    {
        ["000300"] = new("000300", DirectoryPath, ProfileHash, PdfHash, DividendHash),
        ["000016"] = new("000016", @"E:\观澜指数估值软件\guanlan\data\official_factsheets\000016-20260731",
            "3AE77E67E0080C50CA01D3DBDFD22342C43571FCB2840F1B34278EA85653DF90",
            "CEB3514824315ACDD171A8C3860004E69483F25E7F5B0E5F605CB4851C673654"),
        ["000905"] = new("000905", @"E:\观澜指数估值软件\guanlan\data\official_factsheets\000905-20260731",
            "55A58AFB1C6EE5227931E267DDAD0F307A4CAA6D7BFB156058C134DE4EF150C0",
            "E3571433C44401E7FBCDABAFB26CBC212808CFE52988798B2450D203B2469300"),
        ["000922"] = new("000922", @"E:\观澜指数估值软件\guanlan\data\official_factsheets\000922-20260731",
            "4EA3A8AAED4BFBD90A0CB765DDEBF11DD83FA3BEE04405BB5D05164E5A796651",
            "87F47942AD0D700F9168BBEC3539BC29B82BF9DA82FDAEBF1E7761B9B641D428"),
        ["000852"] = new("000852", @"E:\观澜指数估值软件\guanlan\data\official_factsheets\000852-20260731",
            "A185629A5BA4ACDE25F69830330E5BE20D6525CEA4E37D07606C326D9EA85493",
            "BE264E5D69E84DD98B1B863AF41D3E09332137F91F9ED81315C3D4B294EE86E8"),
        ["000688"] = new("000688", @"E:\观澜指数估值软件\guanlan\data\official_factsheets\000688-20260731",
            "392B6229ED887C3A8B9A3E29DDB406954DDF607D77BD8889CD5B7E788FD20644",
            "C754E5AE49029D04C0CB1D90DFE08DB0412E06590329591C629DC1E87ACF9A29"),
        ["000510"] = new("000510", @"E:\观澜指数估值软件\guanlan\data\official_factsheets\000510-20260731",
            "2CF560D85049E7683DB26B8F9F540631E2FA680CB280F2462ED2D66EFF3CC3F7",
            "34B4D0A8F1034AE9ED812720091AAD6850C9FC266D8B1AC9B6B8C4E2725D1E9D"),
    };
    public string LaunchDate => Data.GetProperty("launchDate").GetString()!;
    public string AsOf => Data.GetProperty("asOf").GetString()!;
    public string BaseDate => Data.GetProperty("baseDate").GetString()!;
    public double BaseValue => Data.GetProperty("baseValue").GetDouble();
    public int SampleCount => Data.GetProperty("sampleCount").GetInt32();
    public string Rebalance => Data.GetProperty("rebalance").GetString()!;
    public int SectorCount => Data.GetProperty("sectors").GetArrayLength();
    public int TopHoldingCount => Data.GetProperty("topHoldings").GetArrayLength();
    internal sealed record DividendSnapshot(string AsOf, double Percent);
    internal sealed record MonthlyMetric(string AsOf, double Value, string Unit);

    internal static MonthlyMetric? LoadMonthlyMetric(string? code, string field)
    {
        if (field is not ("peTtm" or "pb" or "dividendYieldPercent")) return null;
        var facts = Load(code);
        if (facts is null || !DateOnly.TryParseExact(facts.AsOf, "yyyy-MM-dd",
                System.Globalization.CultureInfo.InvariantCulture, System.Globalization.DateTimeStyles.None, out var day)
            || day > DateOnly.FromDateTime(DateTime.Today)) return null;
        if (field == "dividendYieldPercent" && LoadDividend(code) is { } dividend)
            return new(dividend.AsOf, dividend.Percent, "%");
        if (!facts.Data.TryGetProperty("fundamentals", out var values)
            || !values.TryGetProperty(field, out var value) || value.ValueKind != JsonValueKind.Number
            || !value.TryGetDouble(out var number) || !double.IsFinite(number) || number <= 0) return null;
        // This is an independently dated monthly fact, never a daily-series fallback.
        return new(facts.AsOf, number, field == "dividendYieldPercent" ? "%" : "x");
    }

    internal static DividendSnapshot? LoadDividend(string? code)
    {
        var facts = Load(code);
        if (facts is null || code is null || !Specs.TryGetValue(code, out var spec) || spec.DividendHash is null) return null;
        try
        {
            var path = Path.Combine(spec.Directory, "dividend-snapshot.json");
            if (new FileInfo(path).Length > 4096) return null;
            return facts.ParseDividend(File.ReadAllBytes(path), DateOnly.FromDateTime(DateTime.Today), spec);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException) { return null; }
    }

    internal DividendSnapshot ParseDividend(byte[] snapshot, DateOnly today)
        => ParseDividend(snapshot, today, Specs[Data.GetProperty("code").GetString()!]);

    private DividendSnapshot ParseDividend(byte[] snapshot, DateOnly today, FactsheetSpec spec)
    {
        if (spec.DividendHash is null || Convert.ToHexString(SHA256.HashData(snapshot)) != spec.DividendHash)
            throw new JsonException("Unreviewed dividend snapshot");
        using var document = JsonDocument.Parse(snapshot);
        var root = document.RootElement;
        if (root.GetProperty("schema").GetString() != "guanlan.factsheet-dividend.v1"
            || root.GetProperty("code").GetString() != Data.GetProperty("code").GetString()
            || root.GetProperty("asOf").GetString() != AsOf
            || root.GetProperty("sourceSha256").GetString() != spec.PdfHash
            || root.GetProperty("unit").GetString() != "percent"
            || root.GetProperty("shareBasis").GetString() != "index_calculation_shares"
            || root.GetProperty("observationKind").GetString() != "dated_factsheet"
            || root.GetProperty("dividendWindow").GetString() != "not_specified"
            || root.GetProperty("dailySeriesEligible").GetBoolean()
            || root.GetProperty("valuationEligible").GetBoolean()
            || !DateOnly.TryParseExact(AsOf, "yyyy-MM-dd", System.Globalization.CultureInfo.InvariantCulture,
                System.Globalization.DateTimeStyles.None, out var date) || date > today
            || !root.GetProperty("value").TryGetDouble(out var value) || !double.IsFinite(value) || value <= 0)
            throw new JsonException("Dividend snapshot evidence mismatch");
        // A dated fact, never a latest daily/TTM input or a percentile component.
        return new(AsOf, value);
    }
    public static OfficialFactsheet? Load(string? code)
    {
        if (code is null || !Specs.TryGetValue(code, out var spec)) return null;
        try
        {
            var profile = Path.Combine(spec.Directory, "profile.json");
            var pdf = Path.Combine(spec.Directory, $"{spec.Code}factsheet.pdf");
            if (new FileInfo(profile).Length > 32768 || new FileInfo(pdf).Length > 8388608) return null;
            return Parse(File.ReadAllBytes(profile), File.ReadAllBytes(pdf), spec);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException) { return null; }
    }
    internal static OfficialFactsheet Parse(byte[] profile, byte[] pdf)
        => Parse(profile, pdf, Specs["000300"]);

    private static OfficialFactsheet Parse(byte[] profile, byte[] pdf, FactsheetSpec spec)
    {
        if (Convert.ToHexString(SHA256.HashData(profile)) != spec.ProfileHash
            || Convert.ToHexString(SHA256.HashData(pdf)) != spec.PdfHash) throw new JsonException("Unreviewed factsheet");
        using var doc = JsonDocument.Parse(profile);
        var root = doc.RootElement;
        if (root.GetProperty("schema").GetString() != "guanlan.official-factsheet.v1"
            || root.GetProperty("code").GetString() != spec.Code
            || root.GetProperty("sourceSha256").GetString() != spec.PdfHash) throw new JsonException("Factsheet identity mismatch");
        // Both raw PDF and structured transcription must match the review. Updates
        // require a new dated directory and review, not silent replacement.
        return new(root.Clone());
    }
}
