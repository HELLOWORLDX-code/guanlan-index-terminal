using System.Text.Json;

namespace GuanlanDesktop.Services;

/// <summary>Validate the backend's dated reciprocal, never manufacture a missing metric.</summary>
internal static class DerivedEarningsYield
{
    internal static bool IsValid(JsonElement observed)
    {
        if (observed.ValueKind != JsonValueKind.Object
            || !observed.TryGetProperty("peTtm", out var peElement)
            || peElement.ValueKind != JsonValueKind.Number || !peElement.TryGetDouble(out var pe)
            || !double.IsFinite(pe) || pe <= 0
            || !observed.TryGetProperty("earningsYield", out var valueElement)
            || valueElement.ValueKind != JsonValueKind.Number || !valueElement.TryGetDouble(out var value)
            || !double.IsFinite(value) || value <= 0
            || !observed.TryGetProperty("derivedFields", out var fields) || fields.ValueKind != JsonValueKind.Object
            || !fields.TryGetProperty("earnings_yield", out var field) || field.ValueKind != JsonValueKind.Object)
            return false;
        bool Match(string name, string expected) => field.TryGetProperty(name, out var element)
            && element.ValueKind == JsonValueKind.String && element.GetString() == expected;
        return Match("parent", "pe_ttm") && Match("unit", "percent") && Match("formula", "100 / pe_ttm")
            && field.TryGetProperty("independentEvidence", out var independent) && independent.ValueKind == JsonValueKind.False
            && double.IsFinite(100 / pe) && Math.Abs(value - 100 / pe) <= Math.Abs(100 / pe) * 1e-12;
    }
}
