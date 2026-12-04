[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [int]$TargetProcessId,
    [int]$CompactWidth = 900,
    [int]$CompactHeight = 760
)

$ErrorActionPreference = "Stop"
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type @'
using System;
using System.Runtime.InteropServices;
public static class GuanlanCompactWindowApi {
    [StructLayout(LayoutKind.Sequential)]
    public struct RECT { public int Left, Top, Right, Bottom; }
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
    [DllImport("user32.dll")] public static extern bool SetWindowPos(
        IntPtr h, IntPtr after, int x, int y, int width, int height, uint flags);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int command);
}
'@

function Find-ByAutomationId {
    param(
        [System.Windows.Automation.AutomationElement]$Root,
        [string]$AutomationId
    )
    $condition = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::AutomationIdProperty,
        $AutomationId)
    return $Root.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $condition)
}

function Write-Result {
    param([hashtable]$Result, [int]$ExitCode)
    $Result | ConvertTo-Json -Depth 5
    exit $ExitCode
}

$process = Get-Process -Id $TargetProcessId -ErrorAction SilentlyContinue
if ($null -eq $process -or $process.ProcessName -ne "GuanlanDesktop") {
    Write-Result -ExitCode 2 -Result @{
        schema = "guanlan.live-winui-compact-surface-audit.v1"
        status = "process_unavailable"
        formalValuationAccepted = $false
    }
}

$backendRoot = Split-Path -Parent $PSScriptRoot
$projectRoot = Split-Path -Parent $backendRoot
$resolvedExecutable = [System.IO.Path]::GetFullPath($process.Path)
$pathAccepted = $resolvedExecutable.StartsWith(
        ([System.IO.Path]::GetFullPath($projectRoot).TrimEnd('\') + '\'),
        [System.StringComparison]::OrdinalIgnoreCase) -and
    $resolvedExecutable.IndexOf('\desktop\GuanlanDesktop\', [System.StringComparison]::OrdinalIgnoreCase) -ge 0
if (-not $pathAccepted -or $process.MainWindowHandle -eq 0) {
    Write-Result -ExitCode 3 -Result @{
        schema = "guanlan.live-winui-compact-surface-audit.v1"
        status = "controlled_window_unavailable"
        executableUnderControlledRoot = $pathAccepted
        formalValuationAccepted = $false
    }
}

$original = New-Object GuanlanCompactWindowApi+RECT
$menuOpened = $false
$more = $null
$result = $null
try {
    # A hidden validation window can retain the system's off-screen minimized
    # coordinates. Use a bounded visible position for the audit, then restore
    # the ordinary 1280x840 research geometry and hide it in finally.
    [void][GuanlanCompactWindowApi]::SetWindowPos(
        $process.MainWindowHandle, [IntPtr]::Zero, 100, 100,
        $CompactWidth, $CompactHeight, 0x0040)
    [void][GuanlanCompactWindowApi]::ShowWindow($process.MainWindowHandle, 5)
    Start-Sleep -Milliseconds 1800

    $window = [System.Windows.Automation.AutomationElement]::FromHandle($process.MainWindowHandle)
    $more = Find-ByAutomationId -Root $window -AutomationId "MoreButton"
    $plot = Find-ByAutomationId -Root $window -AutomationId "DailyResearchPlot"
    $tabs = Find-ByAutomationId -Root $window -AutomationId "IndexResearchTabs"
    if ($null -eq $more -or $null -eq $plot -or $null -eq $tabs) {
        throw "compact_required_surface_missing"
    }
    $invoke = $more.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern)
    ([System.Windows.Automation.InvokePattern]$invoke).Invoke()
    $menuOpened = $true
    Start-Sleep -Milliseconds 900

    $desktop = [System.Windows.Automation.AutomationElement]::RootElement
    $condition = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::AutomationIdProperty,
        "HistoryChartAdvancedSettings")
    $matches = $desktop.FindAll(
        [System.Windows.Automation.TreeScope]::Descendants, $condition)
    $advanced = $null
    foreach ($item in $matches) {
        if ($item.Current.ProcessId -eq $TargetProcessId) {
            $advanced = $item
            break
        }
    }
    $accepted = $null -ne $advanced -and
        -not $advanced.Current.IsOffscreen -and
        $advanced.Current.IsKeyboardFocusable -and
        $process.Responding
    $result = @{
        schema = "guanlan.live-winui-compact-surface-audit.v1"
        status = $(if ($accepted) { "accepted" } else { "rejected" })
        processId = $TargetProcessId
        executableUnderControlledRoot = $pathAccepted
        bounds = @{ width = $CompactWidth; height = $CompactHeight }
        moreButtonPresent = $true
        dailyResearchPlotPresent = $true
        indexResearchTabsPresent = $true
        advancedSettingsPresent = $null -ne $advanced
        advancedSettingsVisible = $null -ne $advanced -and -not $advanced.Current.IsOffscreen
        advancedSettingsKeyboardFocusable = $null -ne $advanced -and $advanced.Current.IsKeyboardFocusable
        formalValuationAccepted = $false
    }
} catch {
    $result = @{
        schema = "guanlan.live-winui-compact-surface-audit.v1"
        status = "rejected"
        errorCode = "compact_surface_verification_failed"
        executableUnderControlledRoot = $pathAccepted
        formalValuationAccepted = $false
    }
} finally {
    if ($menuOpened -and $null -ne $more) {
        try {
            $invoke = $more.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern)
            ([System.Windows.Automation.InvokePattern]$invoke).Invoke()
        } catch { }
    }
    $process.Refresh()
    if (-not $process.HasExited -and $process.MainWindowHandle -ne 0) {
        [void][GuanlanCompactWindowApi]::SetWindowPos(
            $process.MainWindowHandle, [IntPtr]::Zero, 100, 100, 1280, 840, 0x0040)
        Start-Sleep -Milliseconds 300
        [void][GuanlanCompactWindowApi]::ShowWindow($process.MainWindowHandle, 6)
    }
}

Write-Result -ExitCode $(if ($result.status -eq "accepted") { 0 } else { 4 }) -Result $result
