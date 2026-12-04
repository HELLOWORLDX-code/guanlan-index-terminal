using GuanlanDesktop.Services;
int checks = 0;
void Equal(string actual, string expected) { checks++; if(actual != expected) throw new Exception(actual + " != " + expected); }
Equal(ResearchRawReadout.Value(5.5464,"pb"),"5.55x");
Equal(ResearchRawReadout.Value(39.3235,"pe_ttm"),"39.32x");
Equal(ResearchRawReadout.Value(1.25,"dividend_yield"),"1.25%");
Equal(ResearchRawReadout.Value(3424.4007,"close"),"3,424.40 点");
Equal(ResearchRawReadout.Value(null,"pb"),"—");
Equal(ResearchRawReadout.Value(double.NaN,"pb"),"—");
Equal(ResearchRawReadout.Value(double.PositiveInfinity,"pb"),"—");
Equal(ResearchRawReadout.Build("2026-08-28",3424.4007,"pb","PB",5.5464),"2026-08-28 · 收盘 3,424.40 点 · PB 5.55x");
Equal(ResearchRawReadout.Build("2026-08-28",3424.4007,"close","指数点位",3424.4007),"2026-08-28 · 收盘 3,424.40 点");
Console.WriteLine($"PASS {checks} raw readout checks");
