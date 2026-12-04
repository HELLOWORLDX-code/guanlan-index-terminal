[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$projectRoot = $PSScriptRoot
$suiteRoot = Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $projectRoot))
$factsheetEvidence = Join-Path $suiteRoot 'guanlan\data\official_factsheets\000300-20260731'
$projects = Get-ChildItem -LiteralPath (Join-Path $projectRoot 'tests') -Directory -Filter '*.SelfTest' | Sort-Object Name
$failed = [System.Collections.Generic.List[string]]::new()

foreach ($directory in $projects) {
    $project = Get-ChildItem -LiteralPath $directory.FullName -Filter '*.csproj' | Select-Object -First 1
    if ($null -eq $project) {
        $failed.Add("$($directory.Name):missing-project")
        continue
    }
    $arguments = @('run', '--project', $project.FullName, '-c', 'Release')
    if ($directory.Name -eq 'Factsheet.SelfTest') {
        $arguments += @('--', $factsheetEvidence)
    }
    & dotnet @arguments
    if ($LASTEXITCODE -ne 0) {
        $failed.Add($directory.Name)
    }
}

$summary = [ordered]@{
    schema = 'guanlan.desktop-selftest-summary.v1'
    totalProjects = $projects.Count
    failedProjects = $failed.ToArray()
    status = if ($failed.Count -eq 0) { 'pass' } else { 'fail' }
}
$summary | ConvertTo-Json -Compress
if ($failed.Count -ne 0) { exit 1 }
