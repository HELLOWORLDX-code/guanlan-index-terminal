using GuanlanDesktop.Controls;
using System.Text.Json;
using System.Globalization;
int checks = 0;
var dates = Enumerable.Range(0, 10000).Select(i => new DateOnly(1990,1,1).AddDays(i))
    .Where(d => d.DayOfWeek is not DayOfWeek.Saturday and not DayOfWeek.Sunday).ToArray();
using var doc = JsonDocument.Parse(JsonSerializer.Serialize(dates.Select(d => new {tradeDate=d.ToString("yyyy-MM-dd")})));
var cache = new ChartDateCache(doc.RootElement.EnumerateArray());
foreach (var window in new[] {(0,dates.Length-1),(100,200),(1000,3000),(50,50)})
    for(int i=window.Item1;i<=window.Item2;i++)
    {
        double old = (double)(DateOnly.Parse(dates[i].ToString("yyyy-MM-dd"),CultureInfo.InvariantCulture).DayNumber-dates[window.Item1].DayNumber)
            /Math.Max(1,dates[window.Item2].DayNumber-dates[window.Item1].DayNumber);
        if(cache[i]!=dates[i] || cache.Fraction(i,window.Item1,window.Item2)!=old) throw new Exception("date coordinate changed");
        checks++;
    }
foreach(var bad in new[]{"[ {\"tradeDate\":\"2026-01-02\"},{\"tradeDate\":\"2026-01-02\"}]", "[{\"tradeDate\":\"invalid\"}]"})
{
    using var invalid=JsonDocument.Parse(bad);
    bool rejected=false;
    try { _=new ChartDateCache(invalid.RootElement.EnumerateArray()); } catch(Exception e) when(e is FormatException or InvalidDataException){rejected=true;}
    if(!rejected) throw new Exception("invalid date accepted"); checks++;
}
Console.WriteLine($"{checks} date-cache parity/rejection checks passed; {dates.Length} daily dates retained");
