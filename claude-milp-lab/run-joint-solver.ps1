param(
    [Parameter(Mandatory=$true)][string]$InputFile,
    [string]$OutputFile = 'results/joint-result.json',
    [double]$TimeLimit = 30,
    [int]$Seed = 0,
    [ValidatePattern('^[0-9]{8}-[0-9]{6}-[a-f0-9]{6}$')][string]$RunId,
    [switch]$EvaluateOnly
)
$ErrorActionPreference = 'Stop'
$history = Join-Path $PSScriptRoot 'runs/joint'
if ($EvaluateOnly -and !$RunId) { throw 'Specify -RunId for an experimental run.' }
if ($RunId) {
    $runs = @(Get-Item -LiteralPath (Join-Path $history $RunId))
} else {
    $runs = @(Get-ChildItem -LiteralPath $history -Directory -ErrorAction SilentlyContinue | Sort-Object Name -Descending)
}
$selected = $null
foreach ($run in $runs) {
    $auditPath = Join-Path $run.FullName 'audit.json'
    if (!(Test-Path -LiteralPath $auditPath)) { continue }
    $audit = Get-Content -LiteralPath $auditPath -Raw -Encoding utf8 | ConvertFrom-Json
    if (!$audit.integrity -or (!$audit.passed -and !$EvaluateOnly)) { continue }
    $selected = "runs/joint/$($run.Name)/bundle"
    $manifest = Join-Path $PSScriptRoot "$selected/manifest.json"
    if ((Get-FileHash -LiteralPath $manifest -Algorithm SHA256).Hash -ne $audit.manifest) { throw 'Joint manifest mismatch' }
    $files = (Get-Content -LiteralPath $manifest -Raw -Encoding utf8 | ConvertFrom-Json).sha256
    foreach ($entry in $files.PSObject.Properties) {
        $path = Join-Path $PSScriptRoot "$selected/$($entry.Name)"
        if ((Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash -ne $entry.Value) { throw "Changed joint bundle component $($entry.Name)" }
    }
    break
}
if (!$selected) {
    if ($RunId) { throw 'No qualified run. An audited research result can be inspected with -EvaluateOnly.' }
    Write-Output 'No eligible joint policy. Using the previous adaptive release.'
    & (Join-Path $PSScriptRoot 'run-adaptive-solver.ps1') -InputFile $InputFile -OutputFile $OutputFile -TimeLimit $TimeLimit -Seed $Seed -WarmStart off
} else {
    Write-Output "One-shot frozen solver $selected"
    & (Join-Path $PSScriptRoot 'run-transfer-solver.ps1') -BundleDirectory $selected -InputFile $InputFile -OutputFile $OutputFile -TimeLimit $TimeLimit -Seed $Seed -WarmStart off
    $result = Get-Content -LiteralPath ([IO.Path]::GetFullPath($OutputFile,$PSScriptRoot)) -Raw -Encoding utf8 | ConvertFrom-Json
    Write-Output "MILP $($result.formulation), SCIP $($result.selection.profile), $($result.policy_reason)"
}
