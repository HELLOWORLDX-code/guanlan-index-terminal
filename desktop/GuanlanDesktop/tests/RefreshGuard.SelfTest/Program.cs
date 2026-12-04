using GuanlanDesktop.Controls;
int passed = 0;
void Check(bool value, string message) { if (!value) throw new Exception(message); passed++; }
foreach (bool loaded in new[] { false, true })
foreach (bool querying in new[] { false, true })
foreach (bool gesture in new[] { false, true })
foreach (bool editing in new[] { false, true })
{
    var guard = new ChartSettingsRefreshGuard();
    if (editing) guard.Open();
    Check(guard.CanStartBackgroundRefresh(loaded, querying, gesture) ==
        (loaded && !querying && !gesture && !editing), "Background refresh bypassed interaction guard.");
}
var state = new ChartSettingsRefreshGuard();
long revision = state.Revision;
Check(state.CanStartBackgroundRefresh(true, false, false), "Idle loaded chart must refresh.");
Check(!state.CanStartBackgroundRefresh(true, true, false), "Page timer must not cancel explicit query.");
state.Open();
Check(!state.CanPublish(revision), "Settings open must reject in-flight response.");
state.Close();
Check(!state.CanPublish(revision), "Open/close must invalidate stale response.");
Check(state.CanStartBackgroundRefresh(true, false, false), "Next idle tick must recover after editing.");
Check(state.CanPublish(state.Revision), "Current response should publish after recovery.");
Console.WriteLine($"PASS {passed} background-refresh guard checks");
