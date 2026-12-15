param(
    [Parameter(Mandatory=$true)][string]$InputFile,
    [string]$OutputFile = 'results/evolution-result.json',
    [double]$TimeLimit = 30,
    [int]$Seed = 0,
    [ValidatePattern('^[0-9]{8}-[0-9]{6}-[a-f0-9]{6}$')][string]$RunId,
    [switch]$EvaluateOnly,
    [switch]$Deferred
)
$ErrorActionPreference = 'Stop'
$options = @{InputFile=$InputFile;OutputFile=$OutputFile;TimeLimit=$TimeLimit;Seed=$Seed;EvaluateOnly=$EvaluateOnly}
if ($RunId) { $options.RunId = $RunId }
& (Join-Path $PSScriptRoot 'run-operator-solver.ps1') @options -Evolution -Deferred:$Deferred
