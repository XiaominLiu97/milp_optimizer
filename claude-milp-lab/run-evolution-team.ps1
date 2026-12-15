param(
    [ValidateSet('seed','mutate','full')][string]$Step = 'full',
    [ValidateRange(2,6)][int]$Generations = 2,
    [ValidatePattern('^[0-9]{8}-[0-9]{6}-[a-f0-9]{6}$')][string]$ParentTrial
)
$ErrorActionPreference = 'Stop'
$arguments = @('--evolve-step',$Step,'--team','teams/evolution-v4.json','--output','runs/evolution','--generations',"$Generations")
if ($ParentTrial) { $arguments += @('--parent-trial',$ParentTrial) }
& (Join-Path $PSScriptRoot 'run-gateway.ps1') -Mode optimize -BridgePort 0 -ClaudeArguments $arguments
exit $LASTEXITCODE
