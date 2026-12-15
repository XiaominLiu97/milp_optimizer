param([ValidatePattern('^[0-9]{8}-[0-9]{6}-[a-f0-9]{6}$')][string]$DesignId,[switch]$SkipProjection)
$ErrorActionPreference = 'Stop'
$history = Join-Path $PSScriptRoot 'runs/operators'
if (!$DesignId) {
    $before = @(Get-ChildItem -LiteralPath $history -Directory -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Name)
    & (Join-Path $PSScriptRoot 'design-operators.ps1')
    if ($LASTEXITCODE -ne 0) { throw 'Claude Code design failed' }
    $new = @(Get-ChildItem -LiteralPath $history -Directory | Where-Object { $_.Name -notin $before -and $_.Name -match '^[0-9]{8}-[0-9]{6}-[a-f0-9]{6}$' })
    if ($new.Count -ne 1) { throw 'Expected one new team, use -DesignId to specify an approved design.' }
    $DesignId = $new[0].Name
}
$state = Get-Content -LiteralPath (Join-Path $history "$DesignId/state.json") -Raw -Encoding utf8 | ConvertFrom-Json
if ($state.status -ne 'designed') { throw 'Use a reviewed, unused design.' }
$root = '/mnt/' + $PSScriptRoot.Substring(0,1).ToLowerInvariant() + '/' + $PSScriptRoot.Substring(3).Replace('\','/')
& wsl.exe -d Ubuntu-22.04 --cd $root -- .venv-linux/bin/python -X faulthandler -m milp_lab.operator_study "runs/operators/$DesignId"
if ($LASTEXITCODE -ne 0) { throw 'SCIP operator study failed' }
if (!$SkipProjection) {
    & wsl.exe -d Ubuntu-22.04 --cd $root -- .venv-linux/bin/python -X faulthandler -m milp_lab.projection_study "runs/operators/$DesignId"
    if ($LASTEXITCODE -ne 0) { throw 'Follow-up projection study failed' }
}
Write-Output (Join-Path $history "$DesignId/dashboard.html")
