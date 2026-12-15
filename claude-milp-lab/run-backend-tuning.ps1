param([string]$OutputDirectory = '')
$ErrorActionPreference = 'Stop'
if (-not $OutputDirectory) { $OutputDirectory = 'runs/backend-tuning/' + [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssZ') }
$resolved = if ([IO.Path]::IsPathRooted($OutputDirectory)) { [IO.Path]::GetFullPath($OutputDirectory) } else { [IO.Path]::GetFullPath((Join-Path $PSScriptRoot $OutputDirectory)) }
function Convert-ToWslPath([string]$WindowsPath) {
    if ($WindowsPath -notmatch '^([A-Za-z]):[\\/](.*)$') { throw 'Expected a local drive path' }
    return '/mnt/' + $Matches[1].ToLowerInvariant() + '/' + ($Matches[2] -replace '\\','/')
}
$wslRoot = Convert-ToWslPath $PSScriptRoot
$wslOutput = Convert-ToWslPath $resolved
$rootPrefix = $PSScriptRoot.TrimEnd('\') + '\'
if ($resolved.StartsWith($rootPrefix, [StringComparison]::OrdinalIgnoreCase)) {
    @{run=($resolved.Substring($rootPrefix.Length) -replace '\\','/')} | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $PSScriptRoot 'teams/backend-tuning-active.json') -Encoding UTF8
}
& wsl -d Ubuntu-22.04 --cd $wslRoot -- .venv-linux/bin/python tools/tune_scip_backend.py --output $wslOutput
if ($LASTEXITCODE -ne 0) { throw "SCIP tuning failed with exit code $LASTEXITCODE; completed measurements are retained for resume." }
Write-Output "Report: $resolved/report.md"
