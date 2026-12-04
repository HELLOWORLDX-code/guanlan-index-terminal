using GuanlanDesktop.Services;

int checks = 0;
void Check(bool value) { if (!value) throw new Exception($"Date tick check {checks+1} failed"); checks++; }
DateOnly[] Days(DateOnly start, int count) => Enumerable.Range(0,count).Select(start.AddDays).Where(d=>d.DayOfWeek is not DayOfWeek.Saturday and not DayOfWeek.Sunday).ToArray();
IReadOnlyList<ResearchDateTicks.Tick> Ticks(DateOnly[] dates, double width) => ResearchDateTicks.Build(dates, Enumerable.Range(0,dates.Length).Select(i=>i*width/Math.Max(1,dates.Length-1)).ToArray());
var yearly=Days(new(2025,9,1),365);
var monthly=Ticks(yearly,1400);
Check(monthly.Count == 12);
Check(monthly.All(t=>t.Label.Length==7));
Check(monthly.Select(t=>t.Label).Distinct().Count()==monthly.Count);
Check(monthly.All(t=>yearly[t.Index].ToString("yyyy-MM")==t.Label));
var shortDates=Days(new(2026,1,1),25);
Check(Ticks(shortDates,1000).All(t=>t.Label.Length==10));
var longDates=Days(new(2002,1,1),9000);
var years=Ticks(longDates,1500);
Check(years.All(t=>t.Label.Length==4));
Check(years.Select(t=>t.Label).Distinct().Count()==years.Count);
var narrow=Ticks(yearly,300);
Check(narrow.Count<monthly.Count);
Check(narrow.Zip(narrow.Skip(1)).All(p=>p.Second.Left-p.First.Left>=61));
Check(ResearchDateTicks.Build([],[]).Count==0);
Check(Ticks([new DateOnly(2026,1,2)],100).Count==1);
try { ResearchDateTicks.Build([new(2026,1,2),new(2026,1,1)],[0,10]); throw new Exception("unordered accepted"); } catch(ArgumentException){checks++;}
Console.WriteLine($"PASS {checks} date-axis checks");
