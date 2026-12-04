[CmdletBinding()]
param(
    [string]$ProcessName = "GuanlanDesktop",
    [int]$TargetProcessId = 0,
    [int]$MinimumWidth = 900,
    [int]$MinimumHeight = 600
)

$ErrorActionPreference = "Stop"
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes

function ConvertFrom-Utf8Base64 {
    param([string]$Value)
    return [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String($Value))
}

$expectedTitle = ConvertFrom-Utf8Base64 "6KeC5r6c5oyH5pWw5Lyw5YC857uI56uv"
$chartNamePrefix = ConvertFrom-Utf8Base64 "5q+P5pel5Lqk5piT5pel5Zu+6KGo"
$monitorDatePrefix = ConvertFrom-Utf8Base64 "55uR5rWL5pel5pyf77ya"
$pendingLatestText = ConvertFrom-Utf8Base64 "5pyA5paw5Lqk5piT5pel5Lyw5YC85pWw5o2u5bCa5pyq5Y+R5biD"
$previousEffectiveText = ConvertFrom-Utf8Base64 "5b2T5YmN5pi+56S65LiK5LiA5pyJ5pWI5Lqk5piT5pel"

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

function Get-VisibleWindowForProcess {
    param([int]$ProcessId)
    $desktop = [System.Windows.Automation.AutomationElement]::RootElement
    $windows = $desktop.FindAll(
        [System.Windows.Automation.TreeScope]::Children,
        [System.Windows.Automation.Condition]::TrueCondition)
    foreach ($window in $windows) {
        if ($window.Current.ProcessId -eq $ProcessId -and -not $window.Current.IsOffscreen) {
            return $window
        }
    }
    return $null
}

function Write-Result {
    param([hashtable]$Result, [int]$ExitCode)
    $Result | ConvertTo-Json -Depth 6
    exit $ExitCode
}

$processes = if ($TargetProcessId -gt 0) {
    @(Get-Process -Id $TargetProcessId -ErrorAction SilentlyContinue |
        Where-Object { $_.ProcessName -eq $ProcessName })
} else {
    @(Get-Process -Name $ProcessName -ErrorAction SilentlyContinue)
}
if ($processes.Count -eq 0) {
    Write-Result -ExitCode 2 -Result @{
        schema = "guanlan.live-winui-surface-audit.v1"
        status = "process_unavailable"
        formalValuationAccepted = $false
    }
}

$candidate = $null
$window = $null
foreach ($process in $processes) {
    $candidateWindow = Get-VisibleWindowForProcess -ProcessId $process.Id
    if ($null -ne $candidateWindow) {
        $candidate = $process
        $window = $candidateWindow
        break
    }
}

if ($null -eq $window) {
    Write-Result -ExitCode 3 -Result @{
        schema = "guanlan.live-winui-surface-audit.v1"
        status = "window_unavailable"
        processCount = $processes.Count
        respondingProcessCount = @($processes | Where-Object Responding).Count
        formalValuationAccepted = $false
    }
}

$backendRoot = Split-Path -Parent $PSScriptRoot
$projectRoot = Split-Path -Parent $backendRoot
$resolvedExecutable = [System.IO.Path]::GetFullPath($candidate.Path)
$pathAccepted = $resolvedExecutable.StartsWith(
        ([System.IO.Path]::GetFullPath($projectRoot).TrimEnd('\') + '\'),
        [System.StringComparison]::OrdinalIgnoreCase) -and
    $resolvedExecutable.IndexOf('\desktop\GuanlanDesktop\', [System.StringComparison]::OrdinalIgnoreCase) -ge 0
$bounds = $window.Current.BoundingRectangle

$requiredIds = @(
    "GlobalSearchBox",
    "SideNav",
    "ResearchContentScrollViewer",
    "IndexResearchDetailPanel",
    "IndexResearchTabs",
    "DailyResearchPlot",
    "DailyResearchReadout",
    "HistoryChartAdvancedSettings"
)
$advisoryIds = @(
    # WinUI UserControl wrappers and internally generated ComboBox peers do not
    # consistently surface as independent UIA nodes. Their accessible child
    # plot, readout, chart name and financial labels remain mandatory below.
    "DailyResearchChart",
    "DailyResearchQueryStatus",
    "HistoryChartPerspective"
)
$controls = @{}
foreach ($automationId in @($requiredIds + $advisoryIds)) {
    $element = Find-ByAutomationId -Root $window -AutomationId $automationId
    $controls[$automationId] = @{
        present = $null -ne $element
        visible = $null -ne $element -and -not $element.Current.IsOffscreen
    }
}

$all = $window.FindAll(
    [System.Windows.Automation.TreeScope]::Descendants,
    [System.Windows.Automation.Condition]::TrueCondition)
$names = [System.Collections.Generic.List[string]]::new()
foreach ($element in $all) {
    if (-not [string]::IsNullOrWhiteSpace($element.Current.Name)) {
        $names.Add($element.Current.Name)
    }
}

$monitorDate = $names |
    Where-Object { $_.StartsWith($monitorDatePrefix, [System.StringComparison]::Ordinal) -and $_ -match '\d{4}-\d{2}-\d{2}$' } |
    Select-Object -First 1
$hasPendingNotice = @($names | Where-Object {
    $_.IndexOf($pendingLatestText, [System.StringComparison]::Ordinal) -ge 0 -or
    $_.IndexOf($previousEffectiveText, [System.StringComparison]::Ordinal) -ge 0
}).Count -gt 0
$hasChartName = @($names | Where-Object { $_.StartsWith($chartNamePrefix, [System.StringComparison]::Ordinal) }).Count -gt 0
$hasMetricSurface = ($names -contains 'PE-TTM') -and ($names -contains 'PB')
$missingControls = @($requiredIds | Where-Object { -not $controls[$_].present })
$missingAdvisoryControls = @($advisoryIds | Where-Object { -not $controls[$_].present })
$hiddenControls = @($requiredIds | Where-Object { $controls[$_].present -and -not $controls[$_].visible })

$accepted = $candidate.Responding -and
    $pathAccepted -and
    $window.Current.Name -eq $expectedTitle -and
    $bounds.Width -ge $MinimumWidth -and
    $bounds.Height -ge $MinimumHeight -and
    $missingControls.Count -eq 0 -and
    $hasChartName -and
    $hasMetricSurface -and
    -not [string]::IsNullOrWhiteSpace($monitorDate)

Write-Result -ExitCode $(if ($accepted) { 0 } else { 4 }) -Result @{
    schema = "guanlan.live-winui-surface-audit.v1"
    status = $(if ($accepted) { "accepted" } else { "rejected" })
    processId = $candidate.Id
    responding = $candidate.Responding
    executableUnderControlledRoot = $pathAccepted
    windowTitleAccepted = $window.Current.Name -eq $expectedTitle
    bounds = @{
        width = [math]::Round($bounds.Width, 2)
        height = [math]::Round($bounds.Height, 2)
    }
    controls = $controls
    missingControls = $missingControls
    missingAdvisoryControls = $missingAdvisoryControls
    hiddenControls = $hiddenControls
    monitorDate = $monitorDate
    pendingLatestNoticeVisible = $hasPendingNotice
    chartAccessibleNameVisible = $hasChartName
    peTtmAndPbSurfaceVisible = $hasMetricSurface
    formalValuationAccepted = $false
}
