<#
观澜指数估值终端：工作日收盘后监测任务安装脚本。
默认仅预览。仅 -Apply 才会读取/注册计划任务；替换已有任务须同时 -Apply -Force。
#>
[CmdletBinding()]
param(
    [switch]$Apply,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
$TaskName = '观澜-收盘后指数监测更新-v1'
$ControlledRuntimeRoot = 'E:\观澜指数估值软件\guanlan'
$RuntimeRoot = [System.IO.Path]::GetFullPath($PSScriptRoot).TrimEnd('\')
$PythonExe = Join-Path $RuntimeRoot 'runtime\python\python.exe'
$Worker = Join-Path $RuntimeRoot 'guanlan_update_worker.py'
$WorkerArgument = ('-u "{0}"' -f $Worker)

function Stop-Install([string]$Message) {
    throw "观澜每日监测任务未变更：$Message"
}

function Require-ScheduledTasksCommand([string]$Name) {
    if (-not (Get-Command -Name $Name -ErrorAction SilentlyContinue)) {
        Stop-Install "系统缺少计划任务命令：$Name。请启用 Windows ScheduledTasks 组件后重试。"
    }
}

function Get-CanonicalPath([string]$Path) {
    return [System.IO.Path]::GetFullPath($Path).TrimEnd('\')
}

function Get-ApprovedEVolume {
    return [System.IO.DriveInfo]::new('E')
}

function Assert-ApprovedEVolume {
    # DriveInfo is local and side-effect free; do not claim it proves all owner-side SUBST tampering impossible.
    try {
        $drive = Get-ApprovedEVolume
    }
    catch {
        Stop-Install '无法读取 E: 本地卷信息。'
    }
    if ($null -eq $drive -or -not [bool]$drive.IsReady) {
        Stop-Install '拒绝未就绪或无根目录的 E: 卷。'
    }
    if ($drive.DriveType -ne [System.IO.DriveType]::Fixed) {
        Stop-Install "拒绝非固定本地 E: 卷：$($drive.DriveType)"
    }
    if ([string]$drive.Name -ne 'E:\') {
        Stop-Install "拒绝非规范 E: 卷根：$($drive.Name)"
    }
}
function Test-ReparsePoint([string]$Path) {
    $item = Get-Item -LiteralPath $Path -Force -ErrorAction Stop
    return (($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) -or
           (-not [string]::IsNullOrWhiteSpace([string]$item.LinkType)) -or
           (@($item.Target).Count -gt 0)
}

function Assert-ChildOfControlledRoot([string]$Path, [string]$Label) {
    if ([string]::IsNullOrWhiteSpace($Path) -or -not [System.IO.Path]::IsPathRooted($Path) -or $Path -match '^[.][\\/]') {
        Stop-Install "拒绝相对或空 $Label 路径：$Path"
    }
    $candidate = Get-CanonicalPath $Path
    $prefix = $ControlledRuntimeRoot + '\'
    if (-not $candidate.StartsWith($prefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        Stop-Install "$Label 不在受控 E 盘运行根内：$candidate"
    }
    return $candidate
}

function Assert-ControlledRuntimeRoot {
    # Must run before invoking Python or any ScheduledTasks command.
    if ([string]::IsNullOrWhiteSpace($PSScriptRoot) -or $PSScriptRoot -like '\\*' -or $PSScriptRoot -like '//*') {
        Stop-Install '拒绝 UNC 或空运行根。'
    }
    if ($RuntimeRoot -ne $ControlledRuntimeRoot) {
        Stop-Install "拒绝非观澜受控运行根：$RuntimeRoot"
    }


    Assert-ApprovedEVolume


    foreach ($path in @('E:\', 'E:\观澜指数估值软件', $ControlledRuntimeRoot)) {
        if (-not (Test-Path -LiteralPath $path -PathType Container)) {
            Stop-Install "受控根路径缺失：$path"
        }
        if (Test-ReparsePoint $path) {
            Stop-Install "拒绝 reparse/link 受控根路径：$path"
        }
    }

    foreach ($item in @(
        @{ Path = $Worker; Label = '更新进程' },
        @{ Path = (Join-Path $RuntimeRoot 'runtime'); Label = '运行时目录' },
        @{ Path = (Join-Path $RuntimeRoot 'runtime\python'); Label = 'Python 目录' },
        @{ Path = $PythonExe; Label = 'Python 解释器' }
    )) {
        $candidate = Assert-ChildOfControlledRoot ([string]$item.Path) ([string]$item.Label)
        if (Test-Path -LiteralPath $candidate) {
            if (Test-ReparsePoint $candidate) {
                Stop-Install "拒绝 reparse/link $($item.Label)：$candidate"
            }
        }
    }
}

function Test-OwnedExistingTask($ExistingTask) {
    $actions = @($ExistingTask.Actions)
    if ($actions.Count -ne 1) { return $false }
    $action = $actions[0]
    $existingExe = [string]$action.Execute
    $existingArgument = [string]$action.Arguments
    $existingWorkingDirectory = [string]$action.WorkingDirectory
    if ([string]::IsNullOrWhiteSpace($existingExe) -or [string]::IsNullOrWhiteSpace($existingWorkingDirectory)) { return $false }
    return ((Get-CanonicalPath $existingExe) -eq (Get-CanonicalPath $PythonExe)) -and
           ($existingArgument -eq $WorkerArgument) -and
           ((Get-CanonicalPath $existingWorkingDirectory) -eq $RuntimeRoot)
}

# -Force has no preview meaning. Reject it before filesystem, Python, or ScheduledTasks use.
if ($Force -and -not $Apply) {
    Stop-Install '-Force 只能与 -Apply 且同名既有观澜任务一起使用。'
}

# Every mode rejects path substitution before checking runtime files or external commands.
Assert-ControlledRuntimeRoot

# Preview reads only controlled files. It does not invoke Python or ScheduledTasks.
if (-not $Apply) {
    if (-not (Test-Path -LiteralPath $Worker -PathType Leaf)) { Stop-Install "找不到 headless 更新进程：$Worker" }
    if (-not (Test-Path -LiteralPath $PythonExe -PathType Leaf)) { Stop-Install "未找到 E 盘受控运行时：$PythonExe。未注册任务，未启动更新进程。" }
    [ordered]@{
        '状态' = '预览通过，未注册'
        '任务名' = $TaskName
        '运行时' = $PythonExe
        '更新进程' = $Worker
        '计划' = '每个工作日 16:00；当前用户；Interactive/Limited；IgnoreNew'
        '说明' = '默认预览不执行 Python，不查询或注册计划任务。'
    } | ConvertTo-Json -Compress
    return
}

if (-not (Test-Path -LiteralPath $Worker -PathType Leaf)) { Stop-Install "找不到 headless 更新进程：$Worker" }
if (-not (Test-Path -LiteralPath $PythonExe -PathType Leaf)) { Stop-Install "未找到 E 盘受控运行时：$PythonExe。未注册任务，未启动更新进程。" }

try {
    $versionText = (& $PythonExe --version 2>&1 | Out-String).Trim()
    if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($versionText)) { Stop-Install "Python 解释器验证失败：$PythonExe" }
} catch { Stop-Install "Python 解释器无法执行：$PythonExe" }

@('Get-ScheduledTask','New-ScheduledTaskAction','New-ScheduledTaskTrigger','New-ScheduledTaskSettingsSet','New-ScheduledTaskPrincipal','Register-ScheduledTask') | ForEach-Object { Require-ScheduledTasksCommand $_ }
$existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($existing) {
    if (-not $Force) { Stop-Install "计划任务已存在：$TaskName；替换时必须同时显式指定 -Apply -Force。" }
    if (-not (Test-OwnedExistingTask $existing)) { Stop-Install "拒绝替换既有任务：$TaskName 的动作不属于当前观澜 E 盘运行根。" }
} elseif ($Force) { Stop-Install '-Force 只能与 -Apply 且同名既有观澜任务一起使用。' }

$action = New-ScheduledTaskAction -Execute $PythonExe -Argument $WorkerArgument -WorkingDirectory $RuntimeRoot
$trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday, Tuesday, Wednesday, Thursday, Friday -At 4:00PM
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 4)
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force:$Force | Out-Null
Write-Output "已注册计划任务：$TaskName（工作日 16:00；仅监测更新；正式估值未启用）。"