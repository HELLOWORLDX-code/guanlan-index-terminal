using System.Globalization;
using System.Text.Json;

namespace GuanlanDesktop.Services;

public static class LatestPublicationNotice
{
    public static string? Read(JsonElement response, string latestDay)
    {
        if (!DateOnly.TryParseExact(latestDay, "yyyy-MM-dd", CultureInfo.InvariantCulture,
                DateTimeStyles.None, out var latest)) return null;
        if (!response.TryGetProperty("dataCompleteness", out var completeness)
            || completeness.ValueKind != JsonValueKind.Object
            || !completeness.TryGetProperty("calendarStatus", out var calendarStatus)
            || calendarStatus.ValueKind != JsonValueKind.String
            || calendarStatus.GetString() != "normal"
            || !completeness.TryGetProperty("pendingCurrentDates", out var pendingDates)
            || pendingDates.ValueKind != JsonValueKind.Array) return null;

        var laterPending = new HashSet<DateOnly>();
        foreach (var item in pendingDates.EnumerateArray())
        {
            if (item.ValueKind != JsonValueKind.String
                || !DateOnly.TryParseExact(item.GetString(), "yyyy-MM-dd", CultureInfo.InvariantCulture,
                    DateTimeStyles.None, out var pending)) return null;
            if (pending > latest) laterPending.Add(pending);
        }
        if (laterPending.Count == 0) return null;
        return $"待更新 {laterPending.Count:N0} 个交易日 · 当前显示 {latestDay}";
    }
}

public static class LatestDataCompleteness
{
    public static string Read(JsonElement response)
    {
        if (!response.TryGetProperty("dataCompleteness", out var completeness)
            || completeness.ValueKind != JsonValueKind.Object
            || !completeness.TryGetProperty("calendarStatus", out var status)
            || status.ValueKind != JsonValueKind.String)
            return "数据完整性 · 待核验";
        if (status.GetString() != "normal") return "数据完整性 · 交易日历待核验";
        if (!TryCountDates(completeness, "historicalMissingDates", out var missing)
            || !TryCountDates(completeness, "pendingCurrentDates", out var pending))
            return "数据完整性 · 待核验";
        if (missing > 0) return $"数据完整性 · 缺失 {missing:N0} 个交易日";
        if (pending > 0) return $"数据完整性 · 等待 {pending:N0} 个最新交易日";
        return "数据完整性 · 交易日完整";
    }

    private static bool TryCountDates(JsonElement root, string key, out int count)
    {
        count = 0;
        if (!root.TryGetProperty(key, out var values) || values.ValueKind != JsonValueKind.Array) return false;
        var unique = new HashSet<DateOnly>();
        foreach (var value in values.EnumerateArray())
        {
            if (value.ValueKind != JsonValueKind.String
                || !DateOnly.TryParseExact(value.GetString(), "yyyy-MM-dd", CultureInfo.InvariantCulture,
                    DateTimeStyles.None, out var day)) return false;
            unique.Add(day);
        }
        count = unique.Count;
        return true;
    }
}

public static class LatestObservationTimestamp
{
    private static readonly TimeSpan ChinaOffset = TimeSpan.FromHours(8);

    public static string? Read(JsonElement observation, DateTimeOffset now)
    {
        if (observation.ValueKind != JsonValueKind.Object
            || !observation.TryGetProperty("updatedAt", out var value)
            || value.ValueKind != JsonValueKind.String
            || !DateTimeOffset.TryParse(value.GetString(), CultureInfo.InvariantCulture,
                DateTimeStyles.AllowWhiteSpaces, out var updated)
            || updated > now.AddMinutes(5)) return null;
        return $"更新时间 · {updated.ToOffset(ChinaOffset):yyyy-MM-dd HH:mm}";
    }
}
