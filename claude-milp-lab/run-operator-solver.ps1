param(
    [Parameter(Mandatory=$true)][string]$InputFile,
    [string]$OutputFile = 'results/operator-result.json',
    [double]$TimeLimit = 30,
    [int]$Seed = 0,
    [ValidatePattern('^[0-9]{8}-[0-9]{6}-[a-f0-9]{6}$')][string]$RunId,
    [switch]$EvaluateOnly,
    [switch]$Projection,
    [switch]$Evolution,
    [switch]$Deferred
)
$ErrorActionPreference = 'Stop'
if ($Evolution -and $Projection) { throw 'Use one generation at a time.' }
if ($Deferred -and !$Evolution) { throw 'Use -Deferred with -Evolution.' }
$history = Join-Path $PSScriptRoot $(if ($Evolution) { 'runs/evolution' } else { 'runs/operators' })
if ($EvaluateOnly -and !$RunId) { throw 'Specify -RunId with -EvaluateOnly.' }
$common = @{InputFile=$InputFile;OutputFile=$OutputFile;TimeLimit=$TimeLimit;Seed=$Seed}
foreach ($run in (Get-ChildItem -LiteralPath $history -Directory -ErrorAction SilentlyContinue | Sort-Object Name -Descending)) {
    if ($RunId -and $RunId -ne $run.Name) { continue }
    $trial = if ($Projection) { Join-Path $run.FullName 'projection' } elseif ($Deferred) { Join-Path $run.FullName 'deferred' } else { $run.FullName }
    $file = Join-Path $trial 'audit.json'
    if (!(Test-Path -LiteralPath $file)) { continue }
    $audit = Get-Content -LiteralPath $file -Raw -Encoding utf8 | ConvertFrom-Json
    if (!$audit.integrity -or (!$audit.eligible -and !$EvaluateOnly)) { continue }
    if ($Deferred -and !$EvaluateOnly) {
        $inputPath = [IO.Path]::GetFullPath($InputFile,$PSScriptRoot)
        $top = (Get-Content -LiteralPath $inputPath -Raw -Encoding utf8 | ConvertFrom-Json).TopologyParams
        $supported = switch ($top.name) {
            'Mesh' { $top.side_length -in @(2,3) }
            'NDv2' { $top.chassis -eq 1 }
            'DGX1' { $top.chassis -eq 1 }
            'DGX2' { $top.chassis -eq 2 }
            default { $false }
        }
        if (!$supported -or $top.link_overrides) {
            Write-Output 'Outside validated topology sizes. Using the frozen v2 solver.'
            & (Join-Path $PSScriptRoot 'run-joint-solver.ps1') @common
            return
        }
    }
    $bundle = Join-Path $trial 'bundle'
    $manifest = Join-Path $bundle 'manifest.json'
    if ((Get-FileHash -LiteralPath $manifest -Algorithm SHA256).Hash -ne $audit.manifest) { throw 'Changed operator manifest' }
    $hashes = (Get-Content -LiteralPath $manifest -Raw -Encoding utf8 | ConvertFrom-Json).sha256
    foreach ($entry in $hashes.PSObject.Properties) {
        if ((Get-FileHash -LiteralPath (Join-Path $bundle $entry.Name) -Algorithm SHA256).Hash -ne $entry.Value) { throw "Changed component $($entry.Name)" }
    }
    Write-Output "Frozen operator policy $($run.Name)"
    & (Join-Path $PSScriptRoot 'run-transfer-solver.ps1') @common -WarmStart off -BundleDirectory $bundle
    return
}
if ($RunId) { throw 'This run is not qualified. Use -EvaluateOnly with an audited experiment.' }
Write-Output 'No eligible operator release. Retaining joint solver v2.'
& (Join-Path $PSScriptRoot 'run-joint-solver.ps1') @common
