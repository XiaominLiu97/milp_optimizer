param(
    [Parameter(Mandatory=$true)][string]$InputFile,
    [string]$OutputFile = 'results/adaptive-result.json',
    [string]$CachePath = '',
    [double]$TimeLimit = 30,
    [int]$Seed = 0,
    [ValidateSet('auto','always','off')][string]$WarmStart = 'auto'
)
$ErrorActionPreference = 'Stop'
$active = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'teams/adaptive-active.json') -Raw | ConvertFrom-Json
if (-not $active.certified) { throw 'The adaptive policy has not passed calibration and validation.' }
& (Join-Path $PSScriptRoot 'run-transfer-solver.ps1') -InputFile $InputFile -OutputFile $OutputFile -CachePath $CachePath -TimeLimit $TimeLimit -Seed $Seed -WarmStart $WarmStart -BundleDirectory $active.bundle
$solveResult = Get-Content -LiteralPath ([IO.Path]::GetFullPath($OutputFile,$PSScriptRoot)) -Raw | ConvertFrom-Json
Write-Output "SCIP profile: $($solveResult.selection.profile) / $($solveResult.policy_reason)"
