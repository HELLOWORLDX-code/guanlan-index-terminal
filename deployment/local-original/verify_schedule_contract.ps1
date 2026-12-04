# Requires -Version 5.1
<#
.SYNOPSIS
Read-only schedule-contract verifier for Guanlan.

.DESCRIPTION
Verifies only the three approved Task Scheduler definitions. It never starts,
creates, changes, or deletes a task, and never accesses Python, the database,
credentials, or network services.
#>

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$root = 'E:\观澜指数估值软件'
$runtime = Join-Path $root 'guanlan'
$python = Join-Path $runtime 'runtime\python\pythonw.exe'
$monitorScript = Join-Path $runtime 'tools\run_scheduled_research_pipeline.py'
$auditScript = Join-Path $runtime 'tools\run_first5_monitoring_audit.ps1'
$stagedRolloutScript = Join-Path $runtime 'tools\run_authorized_staged_rollout.py'

$expected = @(
    [pscustomobject]@{
        Name = '观澜-收盘后指数监测更新-v1'
        Execute = $python
        Arguments = "-I -B -u `"$monitorScript`" --execute --acknowledge-monitoring-only"
        WorkingDirectory = $runtime
        TriggerTimes = @(16..23 | ForEach-Object { '{0:D2}:10:00' -f $_ })
        ExecutionTimeLimit = 'PT4H'
        WeekdaysOnly = $true
    },
    [pscustomobject]@{
        Name = '观澜-首批五监测验收审计-v1'
        Execute = "$env:WINDIR\System32\WindowsPowerShell\v1.0\powershell.exe"
        Arguments = "-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$auditScript`""
        WorkingDirectory = ''
        TriggerTimes = @(17..23 | ForEach-Object { '{0:D2}:15:00' -f $_ })
        ExecutionTimeLimit = 'PT5M'
        WeekdaysOnly = $true
    },
    [pscustomobject]@{
        Name = '观澜-分阶段监测扩展-v1'
        Execute = $python
        Arguments = "-I -B -u `"$stagedRolloutScript`" --execute --acknowledge-monitoring-only"
        WorkingDirectory = $runtime
        TriggerTimes = @(17..23 | ForEach-Object { '{0:D2}:25:00' -f $_ })
        ExecutionTimeLimit = 'PT4H'
        WeekdaysOnly = $true
    }
)

function Test-ExactValue {
    param([string]$Name, [string]$Actual, [string]$Expected)

    if (-not [string]::Equals($Actual, $Expected, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "$Name does not match the approved schedule contract."
    }
}

$results = foreach ($contract in $expected) {
    $task = Get-ScheduledTask -TaskName $contract.Name -ErrorAction Stop
    if ($task.State -eq 'Disabled' -or $task.Triggers.Count -ne $contract.TriggerTimes.Count -or $task.Actions.Count -ne 1) {
        throw "Task $($contract.Name) has an unexpected state, trigger count, or action count."
    }

    $action = $task.Actions[0]
    Test-ExactValue -Name "$($contract.Name) executable" -Actual ([string]$action.Execute) -Expected $contract.Execute
    Test-ExactValue -Name "$($contract.Name) arguments" -Actual ([string]$action.Arguments) -Expected $contract.Arguments
    Test-ExactValue -Name "$($contract.Name) working directory" -Actual ([string]$action.WorkingDirectory) -Expected $contract.WorkingDirectory
    foreach ($time in $contract.TriggerTimes) {
        $matches = @($task.Triggers | Where-Object {
            $_.Enabled -and ([string]$_.StartBoundary).EndsWith("T$time+08:00", [System.StringComparison]::Ordinal) -and
            ([int]$_.DaysOfWeek -eq 62)
        })
        if ($matches.Count -ne 1) { throw "Task $($contract.Name) does not use the approved trigger $time." }
    }
    if (-not $task.Settings.Hidden -or $task.Settings.MultipleInstances -ne 'IgnoreNew' -or $task.Settings.ExecutionTimeLimit.ToString() -ne $contract.ExecutionTimeLimit) {
        throw "Task $($contract.Name) has an unexpected enabled, concurrency, or time-limit setting."
    }
    if (-not $task.Settings.StartWhenAvailable -or $task.Settings.DisallowStartIfOnBatteries -or $task.Settings.StopIfGoingOnBatteries -or $task.Settings.RunOnlyIfNetworkAvailable -or $task.Settings.RunOnlyIfIdle -or $task.Principal.LogonType -ne 'Interactive' -or $task.Principal.RunLevel -ne 'Limited') {
        throw "Task $($contract.Name) has an unexpected availability, battery, network, idle, or principal setting."
    }

    $info = $task | Get-ScheduledTaskInfo
    [pscustomobject]@{
        TaskName = $contract.Name
        Trigger = ($contract.TriggerTimes -join ',')
        NextRunTime = $info.NextRunTime
        ExecutionTimeLimit = $task.Settings.ExecutionTimeLimit.ToString()
        MultipleInstances = [string]$task.Settings.MultipleInstances
        StartWhenAvailable = [bool]$task.Settings.StartWhenAvailable
        BatteryAllowed = -not [bool]$task.Settings.DisallowStartIfOnBatteries
        ContractStatus = 'PASS'
    }
}

$results | Format-Table -AutoSize
