# Requires -Version 5.1
<#
.SYNOPSIS
Reconcile the Guanlan automatic monitoring task calendars.

.DESCRIPTION
Preview is read-only. -Apply changes only the calendar trigger of the three
approved local tasks after their executable, arguments, working directory,
principal, and task settings are verified. It never starts a task, calls a
provider, opens the database, or accesses credentials.
#>
[CmdletBinding()]
param([switch]$Apply)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$root = 'E:\观澜指数估值软件'
$runtime = Join-Path $root 'guanlan'
$python = Join-Path $runtime 'runtime\python\pythonw.exe'
$monitorScript = Join-Path $runtime 'tools\run_scheduled_research_pipeline.py'
$auditScript = Join-Path $runtime 'tools\run_first5_monitoring_audit.ps1'
$stagedRolloutScript = Join-Path $runtime 'tools\run_authorized_staged_rollout.py'
$weekdays = @('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday')

$expected = @(
    [pscustomobject]@{
        Name = '观澜-收盘后指数监测更新-v1'
        Execute = $python
        Arguments = "-I -B -u `"$monitorScript`" --execute --acknowledge-monitoring-only"
        WorkingDirectory = $runtime
        TriggerTimes = @(16..23 | ForEach-Object { '{0:D2}:10:00' -f $_ })
        ExecutionTimeLimit = 'PT4H'
    },
    [pscustomobject]@{
        Name = '观澜-首批五监测验收审计-v1'
        Execute = "$env:WINDIR\System32\WindowsPowerShell\v1.0\powershell.exe"
        Arguments = "-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$auditScript`""
        WorkingDirectory = ''
        TriggerTimes = @(17..23 | ForEach-Object { '{0:D2}:15:00' -f $_ })
        ExecutionTimeLimit = 'PT5M'
    },
    [pscustomobject]@{
        Name = '观澜-分阶段监测扩展-v1'
        Execute = $python
        Arguments = "-I -B -u `"$stagedRolloutScript`" --execute --acknowledge-monitoring-only"
        WorkingDirectory = $runtime
        TriggerTimes = @(17..23 | ForEach-Object { '{0:D2}:25:00' -f $_ })
        ExecutionTimeLimit = 'PT4H'
    }
)

function Stop-Reconcile([string]$Message) {
    throw "Guanlan schedule calendar was not changed: $Message"
}

function Assert-Exact([string]$Label, [string]$Actual, [string]$Expected) {
    if (-not [string]::Equals($Actual, $Expected, [System.StringComparison]::OrdinalIgnoreCase)) {
        Stop-Reconcile "$Label does not match the approved task contract."
    }
}

function Assert-ApprovedTask($Task, $Contract) {
    if ($Task.State -eq 'Disabled' -or $Task.Actions.Count -ne 1) {
        Stop-Reconcile "$($Contract.Name) has an unexpected state or action count."
    }
    $action = $Task.Actions[0]
    Assert-Exact "$($Contract.Name) executable" ([string]$action.Execute) ([string]$Contract.Execute)
    Assert-Exact "$($Contract.Name) arguments" ([string]$action.Arguments) ([string]$Contract.Arguments)
    Assert-Exact "$($Contract.Name) working directory" ([string]$action.WorkingDirectory) ([string]$Contract.WorkingDirectory)
    if (-not $Task.Settings.Hidden -or $Task.Settings.MultipleInstances -ne 'IgnoreNew' -or $Task.Settings.ExecutionTimeLimit.ToString() -ne $Contract.ExecutionTimeLimit) {
        Stop-Reconcile "$($Contract.Name) has unexpected concurrency or time-limit settings."
    }
    if (-not $Task.Settings.StartWhenAvailable -or $Task.Settings.DisallowStartIfOnBatteries -or $Task.Settings.StopIfGoingOnBatteries -or $Task.Settings.RunOnlyIfNetworkAvailable -or $Task.Settings.RunOnlyIfIdle -or $Task.Principal.LogonType -ne 'Interactive' -or $Task.Principal.RunLevel -ne 'Limited') {
        Stop-Reconcile "$($Contract.Name) has an unexpected availability, battery, network, idle, or principal setting."
    }
}

function Test-WeekdayTriggers($Triggers, [string[]]$TriggerTimes) {
    if (@($Triggers).Count -ne $TriggerTimes.Count) { return $false }
    foreach ($time in $TriggerTimes) {
        $matches = @($Triggers | Where-Object {
            ($_.PSObject.Properties.Name -contains 'DaysOfWeek') -and [bool]$_.Enabled -and
            ([string]$_.StartBoundary).EndsWith("T$time+08:00", [System.StringComparison]::Ordinal) -and
            ([int]$_.DaysOfWeek -eq 62)
        })
        if ($matches.Count -ne 1) { return $false }
    }
    return $true
}

$results = foreach ($contract in $expected) {
    $task = Get-ScheduledTask -TaskName $contract.Name -ErrorAction Stop
    Assert-ApprovedTask $task $contract
    $alreadyWeekdays = Test-WeekdayTriggers $task.Triggers $contract.TriggerTimes
    $changed = $false
    if ($Apply -and -not $alreadyWeekdays) {
        $trigger = foreach ($time in $contract.TriggerTimes) {
            $at = [datetime]::ParseExact($time, 'HH:mm:ss', [System.Globalization.CultureInfo]::InvariantCulture)
            New-ScheduledTaskTrigger -Weekly -DaysOfWeek $weekdays -At $at
        }
        Set-ScheduledTask -TaskName $contract.Name -Trigger $trigger -ErrorAction Stop | Out-Null
        $task = Get-ScheduledTask -TaskName $contract.Name -ErrorAction Stop
        Assert-ApprovedTask $task $contract
        if (-not (Test-WeekdayTriggers $task.Triggers $contract.TriggerTimes)) {
            Stop-Reconcile "$($contract.Name) did not retain the weekday-only calendar after update."
        }
        $alreadyWeekdays = $true
        $changed = $true
    }
    [pscustomobject]@{
        TaskName = $contract.Name
        DesiredCalendar = 'Monday-Friday only'
        CalendarState = if ($alreadyWeekdays) { 'weekday-only' } else { 'needs-apply' }
        Changed = $changed
    }
}

$results | Format-Table -AutoSize
