using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

namespace GuanlanDesktop.Services;

/// <summary>
/// Loads the packaged index-to-model routing policy through a small hash anchor.
/// A missing, altered or malformed policy is deliberately unusable: callers must
/// present the index as awaiting model registration rather than applying a fallback
/// valuation formula.
/// </summary>
public static class AssessmentRoutingPolicy
{
    public const string PolicyRelativePath = "Configuration\\assessment-routing-policy.v1.json";
    public const string TrustAnchorRelativePath = "Configuration\\assessment-routing-policy-trust-anchor.json";

    private const string PolicySchema = "guanlan.desktop-assessment-routing-policy.v1";
    private const string AnchorSchema = "guanlan.desktop-assessment-routing-policy-anchor.v1";
    private const int MaximumPolicyBytes = 16 * 1024;
    private const int MaximumExactRoutes = 32;
    private const int MaximumCategoryRoutes = 32;
    private static readonly Lazy<RoutingPolicy> ConfiguredPolicy = new(LoadConfiguredPolicy);

    public static int ConfiguredExactRouteCount => ConfiguredPolicy.Value.ExactRoutes.Count;
    public static int ConfiguredCategoryRouteCount => ConfiguredPolicy.Value.CategoryRoutes.Count;

    public static bool TryResolveExact(string canonicalId, out string modelKey) =>
        ConfiguredPolicy.Value.ExactRoutes.TryGetValue(canonicalId, out modelKey!);

    public static bool TryResolveCategory(string category, out string modelKey) =>
        ConfiguredPolicy.Value.CategoryRoutes.TryGetValue(category, out modelKey!);

    /// <summary>Deterministic local-only reader used by the packaged app and isolated tests.</summary>
    public static RoutingPolicy Read(string policyPath, string trustAnchorPath)
    {
        try
        {
            var policyBytes = ReadBoundedRegularFile(policyPath, MaximumPolicyBytes);
            var anchorBytes = ReadBoundedRegularFile(trustAnchorPath, 1024);
            if (policyBytes is null || anchorBytes is null || !AnchorMatches(anchorBytes, policyBytes))
            {
                return Empty();
            }

            using var document = JsonDocument.Parse(WithoutUtf8Bom(policyBytes));
            var root = document.RootElement;
            if (!HasExactProperties(root, "schema", "exactRoutes", "categoryRoutes")
                || !HasExactString(root, "schema", PolicySchema)
                || !root.TryGetProperty("exactRoutes", out var exactRoutes)
                || !root.TryGetProperty("categoryRoutes", out var categoryRoutes)
                || !TryReadRoutes(exactRoutes, MaximumExactRoutes, IsCanonicalId, out var exact)
                || !TryReadRoutes(categoryRoutes, MaximumCategoryRoutes, IsShortText, out var categories)
                || exact.ContainsKey("930903")
                || exact.Keys.Any(key => key.Contains("930903", StringComparison.Ordinal)))
            {
                return Empty();
            }

            return new RoutingPolicy(exact, categories);
        }
        catch (Exception exception) when (exception is IOException or UnauthorizedAccessException or JsonException or ArgumentException or FormatException)
        {
            return Empty();
        }
    }

    private static RoutingPolicy LoadConfiguredPolicy() =>
        Read(
            Path.Combine(AppContext.BaseDirectory, PolicyRelativePath),
            Path.Combine(AppContext.BaseDirectory, TrustAnchorRelativePath));

    private static bool TryReadRoutes(
        JsonElement element,
        int maximumRoutes,
        Func<string, bool> keyValidator,
        out IReadOnlyDictionary<string, string> routes)
    {
        routes = EmptyMap();
        var routeCount = element.ValueKind == JsonValueKind.Object ? element.EnumerateObject().Count() : 0;
        if (element.ValueKind != JsonValueKind.Object || routeCount <= 0 || routeCount > maximumRoutes)
        {
            return false;
        }

        var result = new Dictionary<string, string>(StringComparer.Ordinal);
        foreach (var property in element.EnumerateObject())
        {
            var value = property.Value.ValueKind == JsonValueKind.String ? property.Value.GetString() ?? string.Empty : string.Empty;
            if (!keyValidator(property.Name) || !IsModelKey(value) || !result.TryAdd(property.Name, value))
            {
                return false;
            }
        }

        routes = result;
        return true;
    }

    private static bool AnchorMatches(ReadOnlyMemory<byte> anchorBytes, ReadOnlyMemory<byte> policyBytes)
    {
        using var document = JsonDocument.Parse(WithoutUtf8Bom(anchorBytes));
        var root = document.RootElement;
        if (!HasExactProperties(root, "schema", "policySha256")
            || !HasExactString(root, "schema", AnchorSchema)
            || !TryShortString(root, "policySha256", out var expected)
            || expected.Length != 64
            || expected.Any(character => character is not (>= '0' and <= '9' or >= 'A' and <= 'F')))
        {
            return false;
        }

        var actual = Convert.ToHexString(SHA256.HashData(policyBytes.Span));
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

    private static bool IsCanonicalId(string value) =>
        value.Length is >= 4 and <= 24 && value.All(character => char.IsAsciiLetterOrDigit(character));

    private static bool IsModelKey(string value) =>
        value.Length is >= 3 and <= 48 && value.All(character => char.IsAsciiLetterOrDigit(character) || character == '-');

    private static bool IsShortText(string value) =>
        !string.IsNullOrWhiteSpace(value) && value.Length <= 80 && value.All(character => !char.IsControl(character));

    private static RoutingPolicy Empty() => new(EmptyMap(), EmptyMap());
    private static IReadOnlyDictionary<string, string> EmptyMap() => new Dictionary<string, string>(StringComparer.Ordinal);
}

public sealed record RoutingPolicy(
    IReadOnlyDictionary<string, string> ExactRoutes,
    IReadOnlyDictionary<string, string> CategoryRoutes);
