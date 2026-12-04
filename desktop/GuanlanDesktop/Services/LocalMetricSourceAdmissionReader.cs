using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

namespace GuanlanDesktop.Services;

/// <summary>
/// Reads the reviewed basic-metric monitoring-candidate source contract.
/// The contract is hash-pinned and carries only identity and capability state:
/// it never exposes a metric value, provider response, URL, credential, score,
/// percentile, valuation conclusion, or an instruction to start a source call.
/// </summary>
public sealed class LocalMetricSourceAdmissionReader
{
    public const string DefaultContractPath = @"E:\观澜指数估值软件\guanlan\data\index_dailybasic_metrics_admission.v1.json";
    private const string ExpectedContractSha256 = "358C4D3FF453317BFC68A99C8E6087801CA850AE6D6EB3900F967C3C44BD6877";
    private const int MaximumContractBytes = 32 * 1024;
    private static readonly IReadOnlySet<string> ExpectedCandidates = new HashSet<string>(StringComparer.Ordinal)
    { "000300.CSI", "000905.CSI" };
    // The admission contract uses the provider-facing CSI suffix; the signed
    // desktop catalogue uses its exact internal identities. This bridge is
    // deliberately an exact reviewed map, never a generic suffix-stripping rule.
    private static readonly IReadOnlyDictionary<string, string> ContractToCatalogIdentity =
        new Dictionary<string, string>(StringComparer.Ordinal)
        {
            ["000300.CSI"] = "000300",
            ["000905.CSI"] = "000905",
        };
    private static readonly IReadOnlySet<string> ExpectedRejected = new HashSet<string>(StringComparer.Ordinal)
    { "930903", "930903.CSI", "930903.SH", "930903.SZ", "930903.CN", "CSI930903" };

    public LocalMetricSourceAdmissionResult ReadConfigured(IReadOnlySet<string> allowedCanonicalIds) =>
        Read(DefaultContractPath, allowedCanonicalIds);

    public LocalMetricSourceAdmissionResult Read(string contractPath, IReadOnlySet<string> allowedCanonicalIds)
    {
        try
        {
            if (!TryNormalizeAllowedIds(allowedCanonicalIds, out var allowed))
            {
                return LocalMetricSourceAdmissionResult.Restricted();
            }
            if (string.IsNullOrWhiteSpace(contractPath) || !File.Exists(contractPath))
            {
                return LocalMetricSourceAdmissionResult.Unavailable();
            }
            var bytes = ReadRegularFileBytes(Path.GetFullPath(contractPath), MaximumContractBytes);
            if (bytes is null || !FixedTimeHexMatches(SHA256.HashData(bytes), ExpectedContractSha256))
            {
                return LocalMetricSourceAdmissionResult.Restricted();
            }
            return TryReadContract(bytes, allowed, out var candidates)
                ? LocalMetricSourceAdmissionResult.Verified(candidates)
                : LocalMetricSourceAdmissionResult.Restricted();
        }
        catch (Exception exception) when (exception is IOException or UnauthorizedAccessException or ArgumentException or JsonException or CryptographicException)
        {
            return LocalMetricSourceAdmissionResult.Restricted();
        }
    }

    private static bool TryReadContract(byte[] bytes, IReadOnlySet<string> allowed, out IReadOnlySet<string> candidates)
    {
        candidates = new HashSet<string>(StringComparer.Ordinal);
        using var document = ParseUtf8Json(bytes);
        var root = document.RootElement;
        if (!HasExactKeys(root, "capability", "formal_valuation", "hard_reject_code_variants", "provider", "purpose", "routes", "schema_version", "unsupported_first5")
            || !HasExactString(root, "schema_version", "metrics-source-admission-v1")
            || !TryGetString(root, "purpose", out var purpose)
            || purpose.Length is 0 or > 160
            || !root.TryGetProperty("provider", out var provider)
            || !TryReadProvider(provider)
            || !root.TryGetProperty("capability", out var capability)
            || !TryReadCapability(capability)
            || !root.TryGetProperty("formal_valuation", out var formal)
            || !HasExactKeys(formal, "enabled", "reason")
            || !formal.TryGetProperty("enabled", out var enabled)
            || enabled.ValueKind != JsonValueKind.False
            || !TryGetString(formal, "reason", out var formalReason)
            || formalReason.Length is 0 or > 240
            || !root.TryGetProperty("hard_reject_code_variants", out var rejected)
            || !TryReadExactStringSet(rejected, ExpectedRejected)
            || !root.TryGetProperty("unsupported_first5", out var unsupported)
            || !TryReadUnsupportedFirstFive(unsupported)
            || !root.TryGetProperty("routes", out var routes)
            || routes.ValueKind != JsonValueKind.Array
            || routes.GetArrayLength() != ExpectedCandidates.Count)
        {
            return false;
        }

        var result = new HashSet<string>(StringComparer.Ordinal);
        foreach (var route in routes.EnumerateArray())
        {
            if (!TryReadRoute(route, out var canonicalId) || !result.Add(canonicalId))
            {
                return false;
            }
        }
        if (!result.SetEquals(ExpectedCandidates))
        {
            return false;
        }
        var catalogCandidates = result.Select(id => ContractToCatalogIdentity[id]).ToHashSet(StringComparer.Ordinal);
        if (!catalogCandidates.All(allowed.Contains))
        {
            return false;
        }
        candidates = catalogCandidates;
        return true;
    }

    private static bool TryReadProvider(JsonElement provider)
    {
        if (!HasExactKeys(provider, "api_name", "documentation_url", "name", "transport")
            || !HasExactString(provider, "name", "Tushare")
            || !HasExactString(provider, "api_name", "index_dailybasic")
            || !HasExactString(provider, "documentation_url", "https://tushare.pro/document/2?doc_id=128")
            || !provider.TryGetProperty("transport", out var transport))
        {
            return false;
        }
        return HasExactKeys(transport, "allow_proxy", "allow_redirects", "host", "method", "port", "scheme")
            && HasExactString(transport, "scheme", "https")
            && HasExactString(transport, "host", "api.tushare.pro")
            && HasExactString(transport, "method", "POST")
            && transport.TryGetProperty("port", out var port)
            && port.TryGetInt32(out var portValue)
            && portValue == 443
            && transport.TryGetProperty("allow_proxy", out var allowProxy)
            && allowProxy.ValueKind == JsonValueKind.False
            && transport.TryGetProperty("allow_redirects", out var allowRedirects)
            && allowRedirects.ValueKind == JsonValueKind.False;
    }

    private static bool TryReadCapability(JsonElement capability) =>
        HasExactKeys(capability, "entitlement", "production_status", "scope")
        && HasExactString(capability, "production_status", "monitoring_only_pending_e2e_receipt")
        && TryGetString(capability, "entitlement", out var entitlement)
        && entitlement.Length is > 0 and <= 180
        && TryGetString(capability, "scope", out var scope)
        && scope.Length is > 0 and <= 180;

    private static bool TryReadRoute(JsonElement route, out string canonicalId)
    {
        canonicalId = string.Empty;
        if (!HasExactKeys(route, "canonical_code", "metrics_write_enabled", "optional_fields", "provider_code", "reason", "required_fields", "units", "variant")
            || !TryGetString(route, "canonical_code", out canonicalId)
            || !ExpectedCandidates.Contains(canonicalId)
            || !TryGetString(route, "provider_code", out var providerCode)
            || !TryGetString(route, "variant", out var variant)
            || variant != "PR"
            || !TryGetString(route, "reason", out var reason)
            || reason.Length is 0 or > 180
            || !route.TryGetProperty("metrics_write_enabled", out var writeEnabled)
            || writeEnabled.ValueKind != JsonValueKind.True
            || !route.TryGetProperty("required_fields", out var requiredFields)
            || !TryReadExactStringSequence(requiredFields, ["ts_code", "trade_date", "pe", "pe_ttm", "pb"])
            || !route.TryGetProperty("optional_fields", out var optionalFields)
            || !TryReadExactStringSequence(optionalFields, ["turnover_rate"])
            || !route.TryGetProperty("units", out var units)
            || !TryReadUnits(units))
        {
            return false;
        }
        return (canonicalId, providerCode) switch
        {
            ("000300.CSI", "000300.SH") => true,
            ("000905.CSI", "000905.SH") => true,
            _ => false,
        };
    }

    private static bool TryReadUnits(JsonElement units) =>
        HasExactKeys(units, "pb", "pe", "pe_ttm", "trade_date", "ts_code", "turnover_rate")
        && HasExactString(units, "ts_code", "provider_identifier")
        && HasExactString(units, "trade_date", "yyyymmdd")
        && HasExactString(units, "pe", "ratio_x")
        && HasExactString(units, "pe_ttm", "ratio_x")
        && HasExactString(units, "pb", "ratio_x")
        && HasExactString(units, "turnover_rate", "percent");

    private static bool TryReadUnsupportedFirstFive(JsonElement unsupported)
    {
        var expected = new HashSet<string>(StringComparer.Ordinal) { "000922.CSI", "H30269.CSI", "399971.SZ" };
        if (unsupported.ValueKind != JsonValueKind.Array || unsupported.GetArrayLength() != expected.Count) return false;
        var actual = new HashSet<string>(StringComparer.Ordinal);
        foreach (var item in unsupported.EnumerateArray())
        {
            if (!HasExactKeys(item, "canonical_code", "reason")
                || !TryGetString(item, "canonical_code", out var id)
                || !TryGetString(item, "reason", out var reason)
                || reason.Length is 0 or > 180
                || !actual.Add(id)) return false;
        }
        return actual.SetEquals(expected);
    }

    private static bool TryNormalizeAllowedIds(IReadOnlySet<string> allowedIds, out IReadOnlySet<string> normalized)
    {
        normalized = new HashSet<string>(StringComparer.Ordinal);
        if (allowedIds.Count is 0 or > 299) return false;
        var result = new HashSet<string>(StringComparer.Ordinal);
        foreach (var id in allowedIds)
        {
            if (string.IsNullOrWhiteSpace(id) || id.Length > 32 || !id.All(char.IsLetterOrDigit) || id.Contains("930903", StringComparison.Ordinal) || !result.Add(id)) return false;
        }
        normalized = result;
        return true;
    }

    private static bool TryReadExactStringSet(JsonElement element, IReadOnlySet<string> expected)
    {
        if (element.ValueKind != JsonValueKind.Array || element.GetArrayLength() != expected.Count) return false;
        var actual = new HashSet<string>(StringComparer.Ordinal);
        foreach (var item in element.EnumerateArray())
        {
            if (item.ValueKind != JsonValueKind.String || !actual.Add(item.GetString() ?? string.Empty)) return false;
        }
        return actual.SetEquals(expected);
    }

    private static bool TryReadExactStringSequence(JsonElement element, IReadOnlyList<string> expected)
    {
        if (element.ValueKind != JsonValueKind.Array || element.GetArrayLength() != expected.Count) return false;
        return element.EnumerateArray().Select(item => item.ValueKind == JsonValueKind.String ? item.GetString() : null)
            .SequenceEqual(expected, StringComparer.Ordinal);
    }

    private static byte[]? ReadRegularFileBytes(string fullPath, int maximumBytes)
    {
        if (!File.Exists(fullPath) || HasReparsePointInPath(fullPath)) return null;
        using var stream = new FileStream(fullPath, FileMode.Open, FileAccess.Read, FileShare.Read, 4096, FileOptions.SequentialScan);
        if (stream.Length <= 0 || stream.Length > maximumBytes) return null;
        var bytes = GC.AllocateUninitializedArray<byte>((int)stream.Length);
        var offset = 0;
        while (offset < bytes.Length)
        {
            var read = stream.Read(bytes, offset, bytes.Length - offset);
            if (read == 0) return null;
            offset += read;
        }
        return stream.ReadByte() == -1 ? bytes : null;
    }

    private static bool HasReparsePointInPath(string fullPath)
    {
        for (var current = fullPath; ; current = Directory.GetParent(current)?.FullName ?? string.Empty)
        {
            if ((File.GetAttributes(current) & FileAttributes.ReparsePoint) != 0) return true;
            if (Directory.GetParent(current) is null) return false;
        }
    }

    private static JsonDocument ParseUtf8Json(ReadOnlyMemory<byte> bytes) =>
        JsonDocument.Parse(bytes.Length >= 3 && bytes.Span[0] == 0xEF && bytes.Span[1] == 0xBB && bytes.Span[2] == 0xBF ? bytes[3..] : bytes);

    private static bool HasExactKeys(JsonElement item, params string[] expected) =>
        item.ValueKind == JsonValueKind.Object
        && item.EnumerateObject().Select(property => property.Name).Order(StringComparer.Ordinal)
            .SequenceEqual(expected.Order(StringComparer.Ordinal), StringComparer.Ordinal);

    private static bool HasExactString(JsonElement item, string name, string expected) =>
        TryGetString(item, name, out var actual) && string.Equals(actual, expected, StringComparison.Ordinal);

    private static bool TryGetString(JsonElement item, string name, out string value)
    {
        value = string.Empty;
        return item.TryGetProperty(name, out var property)
            && property.ValueKind == JsonValueKind.String
            && (value = property.GetString() ?? string.Empty) is not null;
    }

    private static bool FixedTimeHexMatches(byte[] actual, string expected) =>
        CryptographicOperations.FixedTimeEquals(
            Encoding.ASCII.GetBytes(Convert.ToHexString(actual)),
            Encoding.ASCII.GetBytes(expected));
}

public sealed record LocalMetricSourceAdmissionResult(
    bool IsVerified,
    IReadOnlySet<string> CandidateCanonicalIds,
    string StatusText)
{
    public static LocalMetricSourceAdmissionResult Unavailable() => new(
        false,
        new HashSet<string>(StringComparer.Ordinal),
        "基础指标候选来源：未配置；不展示基础指标或正式估值。");

    public static LocalMetricSourceAdmissionResult Restricted() => new(
        false,
        new HashSet<string>(StringComparer.Ordinal),
        "基础指标候选来源：完整性未通过；不展示基础指标或正式估值。");

    public static LocalMetricSourceAdmissionResult Verified(IReadOnlySet<string> candidates) => new(
        true,
        candidates,
        $"基础指标候选来源：已登记 {candidates.Count:N0} 条；仍待本机许可、当日行情回执与真实闭环，评分与正式估值均未开放。");

    public bool IsCandidate(string canonicalId) => IsVerified && CandidateCanonicalIds.Contains(canonicalId);
}
