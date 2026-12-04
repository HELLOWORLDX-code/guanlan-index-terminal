<# Install the hidden personal-local daily trading-calendar sync task. #>
[CmdletBinding()]
param([switch]$Apply, [switch]$Force)

$ErrorActionPreference = 'Stop'
$TaskName = '观澜-每日交易日历同步-v1'
$Root = 'E:\观澜指数估值软件\guanlan'
$Python = Join-Path $Root 'runtime\python\pythonw.exe'
$Worker = Join-Path $Root 'tools\run_scheduled_calendar_sync.py'
$Arguments = ('-I -B -u "{0}" --execute --acknowledge-personal-local' -f $Worker)

function Full([string]$Path) { [IO.Path]::GetFullPath($Path).TrimEnd('\') }
function Reject([string]$Message) { throw "Guanlan calendar task unchanged: $Message" }

if ($Force -and -not $Apply) { Reject '-Force requires -Apply.' }
foreach ($path in @($Root, (Join-Path $Root 'runtime'), (Join-Path $Root 'runtime\python'),
                     (Join-Path $Root 'tools'), $Python, $Worker)) {
    if (-not (Test-Path -LiteralPath $path)) { Reject "Missing controlled path: $path" }
    $item = Get-Item -LiteralPath $path -Force
    if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
        Reject "Reparse path rejected: $path"
    }
    $full = Full $path
    if ($full -ne (Full $Root) -and -not $full.StartsWith((Full $Root) + '\', [StringComparison]::OrdinalIgnoreCase)) {
        Reject "Path outside controlled root: $full"
    }
}

if (-not $Apply) {
    [ordered]@{status='preview'; taskName=$TaskName; execute=$Python; arguments=$Arguments;
               schedule='daily 00:20; StartWhenAvailable; hidden; no console'; changed=$false} |
        ConvertTo-Json -Compress
    return
}

$existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($null -ne $existing) {
    $actions = @($existing.Actions)
    $owned = $actions.Count -eq 1 -and
             (Full ([string]$actions[0].Execute)) -eq (Full $Python) -and
             ([string]$actions[0].Arguments) -eq $Arguments -and
             (Full ([string]$actions[0].WorkingDirectory)) -eq (Full $Root)
    if (-not $owned) { Reject 'Existing task is not the owned calendar task.' }
    if (-not $Force) { Reject 'Owned task already exists; use -Apply -Force to refresh it.' }
}

$action = New-ScheduledTaskAction -Execute $Python -Argument $Arguments -WorkingDirectory $Root
$trigger = New-ScheduledTaskTrigger -Daily -At ([datetime]::Today.AddMinutes(20))
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 20) -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -Hidden
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" `
    -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger `
    -Settings $settings -Principal $principal -Force:$Force | Out-Null
Write-Output 'Guanlan daily calendar sync task installed.'
