# Requires -Version 5.1
<#
.SYNOPSIS
只读验证观澜自动调度配置。

.DESCRIPTION
这是中文双击入口。核心验证逻辑采用 ASCII 文件名，避免 Windows PowerShell 5
对非 BOM UTF-8 路径解析不稳定。它不会触发、创建、修改或删除计划任务。
#>

$contract = Join-Path $PSScriptRoot 'verify_schedule_contract.ps1'
if (-not (Test-Path -LiteralPath $contract -PathType Leaf)) {
    throw 'Schedule contract verifier is missing.'
}

& $contract
exit $LASTEXITCODE
