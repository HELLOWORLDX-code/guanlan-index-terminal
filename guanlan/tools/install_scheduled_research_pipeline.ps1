<# Migrate the owned Guanlan after-close task to the headless research pipeline. #>
[CmdletBinding()]
param([switch]$Apply, [switch]$Force)

$ErrorActionPreference = 'Stop'
$ProjectFolder = -join @([char]0x89C2,[char]0x6F9C,[char]0x6307,[char]0x6570,[char]0x4F30,[char]0x503C,[char]0x8F6F,[char]0x4EF6)
$TaskName = (-join @([char]0x89C2,[char]0x6F9C)) + '-' + (-join @([char]0x6536,[char]0x76D8,[char]0x540E,[char]0x6307,[char]0x6570,[char]0x76D1,[char]0x6D4B,[char]0x66F4,[char]0x65B0)) + '-v1'
$Root = [IO.Path]::Combine('E:\', $ProjectFolder, 'guanlan')
$Python = Join-Path $Root 'runtime\python\pythonw.exe'
$ConsolePython = Join-Path $Root 'runtime\python\python.exe'
$Worker = Join-Path $Root 'tools\run_scheduled_research_pipeline.py'
$LegacyWorker = Join-Path $Root 'tools\run_authorized_after_close_monitoring.py'
$Arguments = ('-I -B -u "{0}" --execute --acknowledge-monitoring-only' -f $Worker)
$LegacyArguments = ('-I -B -u "{0}" --execute --acknowledge-monitoring-only' -f $LegacyWorker)

function Stop-Migration([string]$Message) { throw "Guanlan scheduled task unchanged: $Message" }
function Canonical([string]$Path) { [IO.Path]::GetFullPath($Path).TrimEnd('\') }
function Is-Reparse([string]$Path) {
    $item = Get-Item -LiteralPath $Path -Force -ErrorAction Stop
    $targets = @($item.Target) | Where-Object { -not [string]::IsNullOrWhiteSpace([string]$_) }
    return (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) -or
           (-not [string]::IsNullOrWhiteSpace([string]$item.LinkType)) -or (@($targets).Count -gt 0)
}
function Assert-ControlledPaths {
    $drive = [IO.DriveInfo]::new('E')
    if (-not $drive.IsReady -or $drive.DriveType -ne [IO.DriveType]::Fixed -or $drive.Name -ne 'E:\') {
        Stop-Migration 'E drive is not a ready fixed local volume.'
    }
    $projectRoot = [IO.Path]::Combine('E:\', $ProjectFolder)
    $controlledPaths = @('E:\', $projectRoot, $Root, (Join-Path $Root 'tools'),
                         (Join-Path $Root 'runtime'), (Join-Path $Root 'runtime\python'),
                         $Python, $ConsolePython, $Worker, $LegacyWorker)
    foreach ($path in $controlledPaths) {
        $full = Canonical $path
        if ($full -ne 'E:' -and $full -ne $Root -and -not $full.StartsWith($Root + '\', [StringComparison]::OrdinalIgnoreCase) -and
            $full -ne $projectRoot) { Stop-Migration "Path outside controlled root: $full" }
        if (-not (Test-Path -LiteralPath $full)) { Stop-Migration "Path missing: $full" }
        if (Is-Reparse $full) { Stop-Migration "Reparse or linked path rejected: $full" }
    }
}
function Is-OwnedTask($Task) {
    $actions = @($Task.Actions)
    if ($actions.Count -ne 1) { return $false }
    $action = $actions[0]
    $known = ([string]$action.Arguments -eq $Arguments) -or ([string]$action.Arguments -eq $LegacyArguments)
    $ownedRuntime = (Canonical ([string]$action.Execute)) -in @((Canonical $Python), (Canonical $ConsolePython))
    return $known -and $ownedRuntime -and
           (Canonical ([string]$action.WorkingDirectory)) -eq (Canonical $Root)
}

if ($Force -and -not $Apply) { Stop-Migration '-Force requires -Apply.' }
Assert-ControlledPaths
if (-not $Apply) {
    [ordered]@{status='preview'; taskName=$TaskName; execute=$Python; arguments=$Arguments;
               schedule='weekdays hourly 16:10-23:10; current user; Limited; IgnoreNew'; changed=$false} | ConvertTo-Json -Compress
    return
}
foreach ($name in @('Get-ScheduledTask','New-ScheduledTaskAction','New-ScheduledTaskTrigger',
                     'New-ScheduledTaskSettingsSet','New-ScheduledTaskPrincipal','Register-ScheduledTask')) {
    if (-not (Get-Command $name -ErrorAction SilentlyContinue)) { Stop-Migration "Missing command: $name" }
}
$existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($null -ne $existing) {
    if (-not $Force) { Stop-Migration 'Existing task migration requires -Apply -Force.' }
    if (-not (Is-OwnedTask $existing)) { Stop-Migration 'Existing task action is not an owned Guanlan action.' }
} elseif ($Force) { Stop-Migration '-Force requires an existing owned task.' }

$action = New-ScheduledTaskAction -Execute $Python -Argument $Arguments -WorkingDirectory $Root
$trigger = foreach ($hour in 16..23) {
    New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday `
        -At ([datetime]::Today.AddHours($hour).AddMinutes(10))
}
$settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Hours 4) `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -Hidden
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force:$Force | Out-Null
Write-Output 'Guanlan task migrated: monitoring plus CSI300 candidate metrics; formal valuation remains disabled.'
