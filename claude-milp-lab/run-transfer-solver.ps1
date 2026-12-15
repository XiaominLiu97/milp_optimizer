param(
    [Parameter(Mandatory=$true)][string]$InputFile,
    [string]$OutputFile = 'results/transfer-result.json',
    [string]$CachePath = '',
    [double]$TimeLimit = 30,
    [int]$Seed = 0,
    [ValidateSet('auto','always','off')][string]$WarmStart = 'auto',
    [string]$BundleDirectory = ''
)
$ErrorActionPreference = 'Stop'
$active = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'teams/transfer-active.json') -Raw | ConvertFrom-Json
function Convert-ToWslPath([string]$Value) {
    $absolute = [IO.Path]::GetFullPath($Value, $PSScriptRoot)
    if ($absolute -notmatch '^[A-Za-z]:\\') { throw 'Expected a local Windows drive path' }
    return '/mnt/' + $absolute.Substring(0,1).ToLowerInvariant() + '/' + $absolute.Substring(3).Replace('\','/')
}
$rootPath = Convert-ToWslPath $PSScriptRoot
$chosenBundle = if ($BundleDirectory) { $BundleDirectory } else { $active.bundle }
$solverPath = Convert-ToWslPath (Join-Path $chosenBundle 'solve.py')
$inputPath = Convert-ToWslPath $InputFile
$outputPath = Convert-ToWslPath $OutputFile
$solverArgs = @($solverPath,'--input',$inputPath,'--output',$outputPath,'--time-limit',"$TimeLimit",'--seed',"$Seed",'--warm-start',$WarmStart)
if ($CachePath) { $solverArgs += @('--cache',(Convert-ToWslPath $CachePath)) }
& wsl -d Ubuntu-22.04 --cd $rootPath -- .venv-linux/bin/python @solverArgs
if ($LASTEXITCODE -ne 0) { throw "Transfer solver exited $LASTEXITCODE" }
