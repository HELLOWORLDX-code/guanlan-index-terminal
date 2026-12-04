[CmdletBinding()]
param([switch]$Apply)

$ErrorActionPreference = 'Stop'
$root = 'E:\观澜指数估值软件\guanlan'
$pythonw = Join-Path $root 'runtime\python\pythonw.exe'
$definitions = @(
    @{ Name='观澜-沪深300成分名单日更-v1'; Script='run_scheduled_membership.py'; Primary='18:10'; Fallback='22:10' },
    @{ Name='观澜-沪深300权重检查-v1'; Script='run_scheduled_weights.py'; Primary='18:20'; Fallback='22:20' }
)

foreach ($definition in $definitions) {
    $task = Get-ScheduledTask -TaskName $definition.Name -ErrorAction Stop
    $actions = @($task.Actions)
    $expectedScript = Join-Path $root ('tools\' + $definition.Script)
    if ($actions.Count -ne 1 -or
        [System.IO.Path]::GetFullPath([string]$actions[0].Execute) -ne [System.IO.Path]::GetFullPath($pythonw) -or
        [System.IO.Path]::GetFullPath([string]$actions[0].WorkingDirectory) -ne [System.IO.Path]::GetFullPath($root) -or
        [string]$actions[0].Arguments -notlike ('*"' + $expectedScript + '"*--execute*') -or
        $task.Principal.LogonType -ne 3 -or $task.Principal.RunLevel -ne 0) {
        throw "拒绝修改不属于观澜受控后台动作的任务：$($definition.Name)"
    }
    $triggers = @(
        New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At $definition.Primary
        New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At $definition.Fallback
    )
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
        -ExecutionTimeLimit (New-TimeSpan -Minutes 3) -RestartCount 2 -RestartInterval (New-TimeSpan -Minutes 10) `
        -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -Hidden
    if ($Apply) {
        Set-ScheduledTask -TaskName $definition.Name -Trigger $triggers -Settings $settings | Out-Null
    }
    [pscustomobject]@{
        TaskName=$definition.Name
        Mode=if($Apply){'updated'}else{'preview'}
        Primary=$definition.Primary
        Fallback=$definition.Fallback
        RestartCount=$task.Settings.RestartCount
        RestartInterval=$task.Settings.RestartInterval
        Hidden=if($Apply){$true}else{[bool]$task.Settings.Hidden}
        Execute=$actions[0].Execute
    }
}
