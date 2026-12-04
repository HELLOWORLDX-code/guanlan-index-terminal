[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$projectRoot = [System.IO.Directory]::GetParent($PSScriptRoot).FullName
$python = Join-Path $projectRoot 'runtime\python\python.exe'
$e2eAudit = Join-Path $PSScriptRoot 'audit_first5_monitoring_e2e.py'
$audit = Join-Path $PSScriptRoot 'audit_first5_monitoring_batch.py'
$tradeDate = (Get-Date).ToString('yyyyMMdd')

foreach ($name in @('TUSHARE_TOKEN', 'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'http_proxy', 'https_proxy', 'all_proxy')) {
    Remove-Item -LiteralPath ("Env:{0}" -f $name) -ErrorAction SilentlyContinue
}

function Write-FirstFiveAuditCheckpoint {
    # Records a bounded start marker so a future natural task run can distinguish
    # scheduler-launch failure from a later audit-gate failure. No provider output,
    # paths, database rows or credential material are persisted.
    try {
        $directory = Join-Path $projectRoot 'runtime\monitoring_audit'
        [System.IO.Directory]::CreateDirectory($directory) | Out-Null
        $fileName = 'first5-task-checkpoint-{0}-{1}.json' -f $tradeDate, [Guid]::NewGuid().ToString('N')
        $target = Join-Path $directory $fileName
        $temporary = Join-Path $directory ('.{0}.tmp' -f $fileName)
        $body = [ordered]@{
            schema = 'guanlan.first5-task-checkpoint-v1'
            trade_date = $tradeDate
            stage = 'started'
            recorded_at = [DateTime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ssZ')
            monitoring_only = $true
            formal_valuation = 'disabled'
        }
        [System.IO.File]::WriteAllText($temporary, ($body | ConvertTo-Json -Compress), (New-Object System.Text.UTF8Encoding($false)))
        [System.IO.File]::Move($temporary, $target)
    }
    catch {
        # Diagnostics are best effort and cannot alter the audit result.
    }
}
function Write-FirstFiveAuditDiagnostic {
    param(
        [Parameter(Mandatory = $true)][string]$Stage,
        [Parameter(Mandatory = $true)][int]$ProcessExitCode,
        [Parameter(Mandatory = $true)][AllowNull()][AllowEmptyCollection()][object]$RawOutput
    )

    # This sidecar deliberately records only bounded task facts. It never writes
    # raw output, database contents, provider responses, paths or credentials.
    try {
        # A silent native exit yields $null, not a one-line response. Preserve
        # the real zero count and still record the process exit code.
        $output = @()
        if ($null -ne $RawOutput) { $output = @($RawOutput) }
        $status = 'invalid'
        $errorCode = 'output_unavailable'
        if ($output.Count -eq 1) {
            try {
                $candidate = $output[0] | ConvertFrom-Json -ErrorAction Stop
                $candidateStatus = [string]$candidate.status
                $candidateError = [string]$candidate.error_code
                if ($candidateStatus -match '^(pass|fail|restricted|success|complete)$') { $status = $candidateStatus }
                if ($candidateError -match '^[a-z0-9_]{1,128}$') { $errorCode = $candidateError }
                elseif ($status -eq 'pass') { $errorCode = '' }
                else { $errorCode = 'audit_result_contract_invalid' }
            }
            catch { $errorCode = 'audit_json_invalid' }
        }
        else { $errorCode = 'audit_output_count_invalid' }

        $directory = Join-Path $projectRoot 'runtime\monitoring_audit'
        [System.IO.Directory]::CreateDirectory($directory) | Out-Null
        $fileName = 'first5-task-diagnostic-{0}-{1}-{2}.json' -f $tradeDate, $Stage, [Guid]::NewGuid().ToString('N')
        $target = Join-Path $directory $fileName
        $temporary = Join-Path $directory ('.{0}.tmp' -f $fileName)
        $body = [ordered]@{
            schema = 'guanlan.first5-task-diagnostic.v1'
            trade_date = $tradeDate
            stage = $Stage
            process_exit_code = $ProcessExitCode
            output_count = $output.Count
            status = $status
            error_code = $errorCode
            recorded_at = [DateTime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ssZ')
            monitoring_only = $true
            formal_valuation = 'disabled'
        }
        [System.IO.File]::WriteAllText($temporary, ($body | ConvertTo-Json -Compress), (New-Object System.Text.UTF8Encoding($false)))
        [System.IO.File]::Move($temporary, $target)
    }
    catch {
        # Diagnostics are best effort and cannot alter the audit result.
    }
}

# PowerShell executes top to bottom: define helpers before invoking them.
Write-FirstFiveAuditCheckpoint
$e2eArguments = @('-E', '-B', $e2eAudit, '--trade-date', $tradeDate)
# Windows PowerShell 5 turns redirected native stderr into ErrorRecord objects.
# Capture them without a terminating Stop so the bounded diagnostic can persist.
# The process exit code and output contract below still fail the task closed.
$previousErrorActionPreference = $ErrorActionPreference
try {
    $ErrorActionPreference = 'Continue'
    $e2eRawOutput = & $python @e2eArguments 2>&1
    $e2eExitCode = $LASTEXITCODE
}
finally { $ErrorActionPreference = $previousErrorActionPreference }
if ($e2eExitCode -ne 0 -or @($e2eRawOutput).Count -ne 1) {
    Write-FirstFiveAuditDiagnostic -Stage 'e2e-process' -ProcessExitCode $e2eExitCode -RawOutput $e2eRawOutput
    exit 1
}

try {
    $e2eCandidate = $e2eRawOutput | ConvertFrom-Json -ErrorAction Stop
    # Scope comes from the audit's batch-start admission lookup, not today's
    # rollout state. Reject absent/coerced counts instead of accepting any >=5.
    $expectedRows = $e2eCandidate.expected_monitoring_rows
    $acceptedRows = $e2eCandidate.accepted_monitoring_rows
    $integerCounts = ($expectedRows -is [int] -or $expectedRows -is [long]) -and ($acceptedRows -is [int] -or $acceptedRows -is [long])
    if (-not $integerCounts -or $expectedRows -lt 5 -or $expectedRows -gt 299 -or $acceptedRows -ne $expectedRows -or $e2eCandidate.status -ne 'pass' -or $e2eCandidate.trade_date -ne $tradeDate -or $e2eCandidate.batch_status -ne 'success' -or $e2eCandidate.formal_valuation_rows -ne 0 -or $e2eCandidate.desktop_status_envelope -ne 'verified' -or $e2eCandidate.desktop_market_envelope -ne 'verified') {
        Write-FirstFiveAuditDiagnostic -Stage 'e2e-contract' -ProcessExitCode $e2eExitCode -RawOutput $e2eRawOutput
        exit 1
    }
}
catch {
    Write-FirstFiveAuditDiagnostic -Stage 'e2e-json' -ProcessExitCode $e2eExitCode -RawOutput $e2eRawOutput
    exit 1
}

$pythonArguments = @('-E', '-B', $audit, '--latest-scheduled-trade-date', $tradeDate)
$previousErrorActionPreference = $ErrorActionPreference
try {
    $ErrorActionPreference = 'Continue'
    $rawOutput = & $python @pythonArguments 2>&1
    $exitCode = $LASTEXITCODE
}
finally { $ErrorActionPreference = $previousErrorActionPreference }
if ($exitCode -ne 0 -or @($rawOutput).Count -ne 1) {
    Write-FirstFiveAuditDiagnostic -Stage 'batch-process' -ProcessExitCode $exitCode -RawOutput $rawOutput
    exit 1
}

try {
    $candidate = $rawOutput | ConvertFrom-Json -ErrorAction Stop
    if ($candidate.status -ne 'pass' -or $candidate.schema -ne 'guanlan-first5-monitoring-audit-v1' -or $candidate.trade_date -ne $tradeDate -or $candidate.monitoring_only -ne $true -or $candidate.formal_valuation -ne 'disabled') {
        Write-FirstFiveAuditDiagnostic -Stage 'batch-contract' -ProcessExitCode $exitCode -RawOutput $rawOutput
        exit 1
    }
}
catch {
    Write-FirstFiveAuditDiagnostic -Stage 'batch-json' -ProcessExitCode $exitCode -RawOutput $rawOutput
    exit 1
}
