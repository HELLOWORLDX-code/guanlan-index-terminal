using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using GuanlanDesktop.Models;

namespace GuanlanDesktop.Services;

/// <summary>
/// Loads the packaged assessment-model registry through a small hash anchor.
/// If the local registry is missing, stale, malformed, reparse-backed, or altered,
/// it returns no rule so callers fail closed to a restricted model-registration state.
/// </summary>
public static class AssessmentModelRegistry
{
    public const string RegistryRelativePath = "Configuration\\assessment-model-registry.v1.json";
    public const string TrustAnchorRelativePath = "Configuration\\assessment-model-registry-trust-anchor.json";
    // Bump this only together with a reviewed registry schema/content revision.
    // The packaged trust anchor then binds this declared version to exact bytes.
    public const string ModelVersion = "assessment-registry.v2";
    public const string UnregisteredModelVersion = "unregistered";

    private const string RegistrySchema = "guanlan.desktop-assessment-model-registry.v1";
    private const string AnchorSchema = "guanlan.desktop-assessment-model-registry-anchor.v1";
    private const int MaximumRegistryBytes = 32 * 1024;
    // The registry contains the 13 reusable model families plus the five
    // reviewed exact profiles for the first representative index cohort.
    // Keep a bounded upper limit so an altered package cannot turn this into
    // an unreviewed arbitrary rule store.
    private const int MaximumRules = 24;
    private static readonly Lazy<IReadOnlyDictionary<string, AssessmentModelDefinition>> ConfiguredRules = new(LoadConfiguredRules);

    /// <summary>
    /// Number of hash-verified model definitions loaded from the packaged
    /// registry. A malformed or altered registry reports zero rather than a
    /// plausible count, so callers never present an unverified model library.
    /// </summary>
    public static int ConfiguredModelCount => ConfiguredRules.Value.Count;

    public static bool TryResolve(string key, out AssessmentModelDefinition definition) =>
        ConfiguredRules.Value.TryGetValue(key, out definition!);

    /// <summary>
    /// Deterministic local-only reader used by the packaged application and isolated tests.
    /// Any invalid path, anchor, hash, or schema produces an empty registry.
    /// </summary>
    public static IReadOnlyDictionary<string, AssessmentModelDefinition> Read(string registryPath, string trustAnchorPath)
    {
        try
        {
            var registryBytes = ReadBoundedRegularFile(registryPath, MaximumRegistryBytes);
            var anchorBytes = ReadBoundedRegularFile(trustAnchorPath, 1024);
            if (registryBytes is null || anchorBytes is null || !AnchorMatches(anchorBytes, registryBytes))
            {
                return Empty();
            }

            using var document = JsonDocument.Parse(WithoutUtf8Bom(registryBytes));
            var root = document.RootElement;
            if (!HasExactProperties(root, "schema", "rules")
                || !HasExactString(root, "schema", RegistrySchema)
                || !root.TryGetProperty("rules", out var rules)
                || rules.ValueKind != JsonValueKind.Array
                || rules.GetArrayLength() is <= 0 or > MaximumRules)
            {
                return Empty();
            }

            var result = new Dictionary<string, AssessmentModelDefinition>(StringComparer.Ordinal);
            foreach (var rule in rules.EnumerateArray())
            {
                if (!TryReadRule(rule, out var definition) || !result.TryAdd(definition.Key, definition))
                {
                    return Empty();
                }
            }

            return result;
        }
        catch (Exception exception) when (exception is IOException or UnauthorizedAccessException or JsonException or ArgumentException or FormatException)
        {
            return Empty();
        }
    }

    private static IReadOnlyDictionary<string, AssessmentModelDefinition> LoadConfiguredRules() =>
        Read(
            Path.Combine(AppContext.BaseDirectory, RegistryRelativePath),
            Path.Combine(AppContext.BaseDirectory, TrustAnchorRelativePath));

    private static bool TryReadRule(JsonElement element, out AssessmentModelDefinition definition)
    {
        definition = default!;
        if (!HasExactProperties(element, "key", "modelFamily", "requiredMetrics", "minimumHistoryPoints", "guardrail", "evaluationComponents")
            || !TryShortString(element, "key", out var key)
            || !TryShortString(element, "modelFamily", out var family)
            || !TryShortString(element, "guardrail", out var guardrail)
            || !element.TryGetProperty("minimumHistoryPoints", out var pointsElement)
            || !pointsElement.TryGetInt32(out var minimumHistoryPoints)
            || minimumHistoryPoints is < 252 or > 10_000
            || !element.TryGetProperty("requiredMetrics", out var metricsElement)
            || metricsElement.ValueKind != JsonValueKind.Array
            || metricsElement.GetArrayLength() is <= 0 or > 8)
        {
            return false;
        }

        var metrics = new List<string>(metricsElement.GetArrayLength());
        var seen = new HashSet<string>(StringComparer.Ordinal);
        foreach (var metric in metricsElement.EnumerateArray())
        {
            var value = metric.ValueKind == JsonValueKind.String ? metric.GetString() ?? string.Empty : string.Empty;
            if (!IsShortText(value) || !seen.Add(value))
            {
                return false;
            }

            metrics.Add(value);
        }

        if (!element.TryGetProperty("evaluationComponents", out var componentsElement)
            || !TryReadComponents(componentsElement, metrics, out var components))
        {
            return false;
        }

        definition = new AssessmentModelDefinition(key, family, metrics, minimumHistoryPoints, guardrail, components);
        return true;
    }

    private static bool TryReadComponents(
        JsonElement element,
        IReadOnlyCollection<string> requiredMetrics,
        out IReadOnlyList<AssessmentComponent> components)
    {
        components = Array.Empty<AssessmentComponent>();
        if (element.ValueKind != JsonValueKind.Array
            || element.GetArrayLength() != requiredMetrics.Count)
        {
            return false;
        }

        var result = new List<AssessmentComponent>(element.GetArrayLength());
        var seen = new HashSet<string>(StringComparer.Ordinal);
        var scoringWeight = 0;
        foreach (var item in element.EnumerateArray())
        {
            if (!HasExactProperties(item, "metric", "role", "direction", "weightBps")
                || !TryShortString(item, "metric", out var metric)
                || !TryShortString(item, "role", out var role)
                || !TryShortString(item, "direction", out var direction)
                || !item.TryGetProperty("weightBps", out var weightElement)
                || !weightElement.TryGetInt32(out var weight)
                || !requiredMetrics.Contains(metric, StringComparer.Ordinal)
                || !seen.Add(metric)
                || weight is < 0 or > 10_000)
            {
                return false;
            }

            var isValuation = string.Equals(role, "valuation", StringComparison.Ordinal);
            var isContext = string.Equals(role, "context", StringComparison.Ordinal);
            if ((!isValuation && !isContext)
                || (isValuation && (weight <= 0 || direction is not ("lower_is_cheaper" or "higher_is_cheaper")))
                || (isContext && (weight != 0 || direction != "context_only")))
            {
                return false;
            }

            if (isValuation)
            {
                scoringWeight += weight;
            }

            result.Add(new AssessmentComponent(metric, role, direction, weight));
        }

        // A zero-weight blueprint is valid only for a family whose quantitative
        // valuation representation has not yet been approved (for example a
        // strategy/factor route). It remains model-registered but cannot produce
        // a formal numeric position until a later reviewed registry revision.
        if (scoringWeight is not (0 or 10_000) || seen.Count != requiredMetrics.Count)
        {
            return false;
        }

        components = result;
        return true;
    }

    private static bool AnchorMatches(ReadOnlyMemory<byte> anchorBytes, ReadOnlyMemory<byte> registryBytes)
    {
        using var document = JsonDocument.Parse(WithoutUtf8Bom(anchorBytes));
        var root = document.RootElement;
        if (!HasExactProperties(root, "schema", "registrySha256")
            || !HasExactString(root, "schema", AnchorSchema)
            || !TryShortString(root, "registrySha256", out var expected)
            || expected.Length != 64
            || expected.Any(character => character is not (>= '0' and <= '9' or >= 'A' and <= 'F')))
        {
            return false;
        }

        var actual = Convert.ToHexString(SHA256.HashData(registryBytes.Span));
        return CryptographicOperations.FixedTimeEquals(Encoding.ASCII.GetBytes(actual), Encoding.ASCII.GetBytes(expected));
    }

    private static byte[]? ReadBoundedRegularFile(string path, int maximumBytes)
    {
        try
        {
            var fullPath = Path.GetFullPath(path);
            if (!File.Exists(fullPath) || HasReparsePointInPath(fullPath))
            {
                return null;
            }

            using var stream = new FileStream(fullPath, FileMode.Open, FileAccess.Read, FileShare.Read, 4096, FileOptions.SequentialScan);
            if (stream.Length <= 0 || stream.Length > maximumBytes)
            {
                return null;
            }

            var bytes = GC.AllocateUninitializedArray<byte>((int)stream.Length);
            var offset = 0;
            while (offset < bytes.Length)
            {
                var read = stream.Read(bytes, offset, bytes.Length - offset);
                if (read == 0)
                {
                    return null;
                }

                offset += read;
            }

            return stream.ReadByte() == -1 ? bytes : null;
        }
        catch (Exception exception) when (exception is IOException or UnauthorizedAccessException or ArgumentException or NotSupportedException)
        {
            return null;
        }
    }

    private static bool HasReparsePointInPath(string fullPath)
    {
        for (var current = fullPath; ;)
        {
            if ((File.GetAttributes(current) & FileAttributes.ReparsePoint) != 0)
            {
                return true;
            }

            var parent = Directory.GetParent(current);
            if (parent is null)
            {
                return false;
            }

            current = parent.FullName;
        }
    }

    private static ReadOnlyMemory<byte> WithoutUtf8Bom(ReadOnlyMemory<byte> bytes) =>
        bytes.Length >= 3 && bytes.Span[0] == 0xEF && bytes.Span[1] == 0xBB && bytes.Span[2] == 0xBF ? bytes[3..] : bytes;

    private static bool HasExactProperties(JsonElement element, params string[] names) =>
        element.ValueKind == JsonValueKind.Object
        && element.EnumerateObject().Count() == names.Length
        && element.EnumerateObject().All(property => names.Contains(property.Name, StringComparer.Ordinal));

    private static bool HasExactString(JsonElement element, string name, string expected) =>
        TryShortString(element, name, out var value) && string.Equals(value, expected, StringComparison.Ordinal);

    private static bool TryShortString(JsonElement element, string name, out string value)
    {
        value = string.Empty;
        return element.TryGetProperty(name, out var property)
            && property.ValueKind == JsonValueKind.String
            && IsShortText(value = property.GetString() ?? string.Empty);
    }

    private static bool IsShortText(string value) =>
        !string.IsNullOrWhiteSpace(value) && value.Length <= 240 && value.All(character => !char.IsControl(character));

    private static IReadOnlyDictionary<string, AssessmentModelDefinition> Empty() =>
        new Dictionary<string, AssessmentModelDefinition>(StringComparer.Ordinal);
}
