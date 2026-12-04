using System.Text.Json;

namespace GuanlanDesktop.Controls;

/// <summary>Filters server-authored segments only; never filters daily calculation rows.</summary>
internal static class ChartSegmentSelection
{
    public static int[] Match(JsonElement[] segments, JsonElement[] levels, int filter)
    {
        if (filter < 0 || filter > levels.Length) return [];
        string? label = filter == 0 ? null : levels[filter - 1].GetProperty("label").GetString();
        return Enumerable.Range(0, segments.Length).Where(i => filter == 0
            || segments[i].GetProperty("level").GetString() == label).ToArray();
    }

    public static int Locate(int[] candidates, int current, int direction)
    {
        var matching = direction == 0 ? candidates : direction < 0
            ? candidates.Where(i => current < 0 || i < current).ToArray()
            : candidates.Where(i => i > current).ToArray();
        return matching.Length == 0 ? -1 : direction > 0 ? matching[0] : matching[^1];
    }
}
