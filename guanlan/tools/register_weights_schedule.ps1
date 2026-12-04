$ErrorActionPreference = 'Stop'
# Explicit opt-in registration only. Never start or modify other tasks.
$root = 'E:\观澜指数估值软件\guanlan'
$name = '观澜-沪深300权重检查-v1'
if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) {
    throw 'Weight task already exists; inspect it before any update.'
}
$launcher = Join-Path $root 'runtime\python\pythonw.exe'
$script = Join-Path $root 'tools\run_scheduled_weights.py'
if (!(Test-Path -LiteralPath $launcher -PathType Leaf) -or !(Test-Path -LiteralPath $script -PathType Leaf)) {
    throw 'Missing deployed weight runtime or script.'
}
$existing = Get-ScheduledTask -TaskName '观澜-沪深300成分名单日更-v1'
if ($existing.Principal.LogonType -ne 3 -or $existing.Principal.RunLevel -ne 0) {
    throw 'Existing task is not interactive limited; do not inherit elevated settings.'
}
$action = New-ScheduledTaskAction -Execute $launcher -Argument ('-E -B "' + $script + '" --execute') -WorkingDirectory $root
$trigger = @(
    New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At '18:20'
    New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At '22:20'
)
$principal = New-ScheduledTaskPrincipal -UserId $existing.Principal.UserId -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 3) -RestartCount 2 -RestartInterval (New-TimeSpan -Minutes 10) `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -Hidden
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Principal $principal -Settings $settings `
    -Description '沪深300官方权重每日检查；完整新版本追加原库并发布本机受保护快照。保留来源实际日期，仅个人本地研究。' | Out-Null
$installed = Get-ScheduledTask -TaskName $name
$info = Get-ScheduledTaskInfo -TaskName $name
[pscustomobject]@{ TaskName=$installed.TaskName; State=[string]$installed.State;
    Actions=@($installed.Actions | Select-Object Execute,Arguments,WorkingDirectory);
    Principal=($installed.Principal | Select-Object UserId,LogonType,RunLevel);
    Triggers=@($installed.Triggers | Select-Object StartBoundary,DaysOfWeek);
    NextRunTime=$info.NextRunTime; LastTaskResult=$info.LastTaskResult } | ConvertTo-Json -Depth 5
