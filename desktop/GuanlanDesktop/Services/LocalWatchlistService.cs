using System.Text.Json;

namespace GuanlanDesktop.Services;

/// <summary>
/// Stores only the user's verified catalog identities for a local watchlist.
/// This service never stores prices, metrics, source text, credentials, or
/// valuation data. Invalid or unrecognized entries fail closed to an empty set.
/// </summary>
public sealed class LocalWatchlistService
{
    public const string DefaultDirectory = @"E:\观澜指数估值软件\guanlan\runtime\watchlist";
    private const string FileName = "watchlist.v1.json";
    private const string Schema = "guanlan.local-watchlist.v1";
    private const int MaximumFileBytes = 16 * 1024;
    private readonly string _directory;

    public LocalWatchlistService(string? directory = null) => _directory = directory ?? DefaultDirectory;

    public IReadOnlySet<string> Read(IReadOnlySet<string> allowedCanonicalIds)
    {
        try
        {
            var path = GetWatchlistPath();
            if (!File.Exists(path))
            {
                return new HashSet<string>(StringComparer.Ordinal);
            }

            var info = new FileInfo(path);
            if (info.Length <= 0 || info.Length > MaximumFileBytes || info.Attributes.HasFlag(FileAttributes.ReparsePoint))
            {
                return new HashSet<string>(StringComparer.Ordinal);
            }

            var bytes = File.ReadAllBytes(path);
            using var document = JsonDocument.Parse(StripUtf8Bom(bytes));
            var root = document.RootElement;
            if (!HasExactKeys(root, "ids", "schema")
                || !TryGetString(root, "schema", out var schema)
                || !string.Equals(schema, Schema, StringComparison.Ordinal)
                || !root.TryGetProperty("ids", out var idsElement)
                || idsElement.ValueKind != JsonValueKind.Array
                || idsElement.GetArrayLength() > allowedCanonicalIds.Count)
            {
                return new HashSet<string>(StringComparer.Ordinal);
            }

            var ids = new HashSet<string>(StringComparer.Ordinal);
            foreach (var item in idsElement.EnumerateArray())
            {
                if (item.ValueKind != JsonValueKind.String
                    || string.IsNullOrWhiteSpace(item.GetString())
                    || !allowedCanonicalIds.Contains(item.GetString()!)
                    || !ids.Add(item.GetString()!))
                {
                    return new HashSet<string>(StringComparer.Ordinal);
                }
            }

            return ids;
        }
        catch (Exception exception) when (exception is IOException or UnauthorizedAccessException or JsonException or ArgumentException)
        {
            return new HashSet<string>(StringComparer.Ordinal);
        }
    }

    public bool SetMembership(string canonicalId, bool shouldInclude, IReadOnlySet<string> allowedCanonicalIds)
    {
        if (string.IsNullOrWhiteSpace(canonicalId) || !allowedCanonicalIds.Contains(canonicalId))
        {
            return false;
        }

        try
        {
            var ids = Read(allowedCanonicalIds).ToHashSet(StringComparer.Ordinal);
            if (shouldInclude)
            {
                ids.Add(canonicalId);
            }
            else
            {
                ids.Remove(canonicalId);
            }

            Directory.CreateDirectory(_directory);
            var path = GetWatchlistPath();
            var temporary = path + ".new";
            var payload = JsonSerializer.Serialize(new { schema = Schema, ids = ids.Order(StringComparer.Ordinal).ToArray() });
            File.WriteAllText(temporary, payload, new System.Text.UTF8Encoding(encoderShouldEmitUTF8Identifier: true));
            File.Move(temporary, path, overwrite: true);
            return true;
        }
        catch (Exception exception) when (exception is IOException or UnauthorizedAccessException or ArgumentException or NotSupportedException)
        {
            return false;
        }
    }

    private string GetWatchlistPath()
    {
        var root = Path.GetFullPath(_directory);
        var candidate = Path.GetFullPath(Path.Combine(root, FileName));
        var relative = Path.GetRelativePath(root, candidate);
        if (Path.IsPathRooted(relative) || relative.StartsWith("..", StringComparison.Ordinal))
        {
            throw new ArgumentException("Watchlist path escapes its configured directory.");
        }

        return candidate;
    }

    private static ReadOnlyMemory<byte> StripUtf8Bom(byte[] bytes) =>
        bytes.Length >= 3 && bytes[0] == 0xEF && bytes[1] == 0xBB && bytes[2] == 0xBF ? bytes.AsMemory(3) : bytes;

    private static bool HasExactKeys(JsonElement element, params string[] expected) =>
        element.ValueKind == JsonValueKind.Object
        && element.EnumerateObject().Select(property => property.Name).Order(StringComparer.Ordinal)
            .SequenceEqual(expected.Order(StringComparer.Ordinal), StringComparer.Ordinal);

    private static bool TryGetString(JsonElement element, string name, out string value)
    {
        value = string.Empty;
        return element.TryGetProperty(name, out var property)
            && property.ValueKind == JsonValueKind.String
            && (value = property.GetString() ?? string.Empty) is not null;
    }
}
