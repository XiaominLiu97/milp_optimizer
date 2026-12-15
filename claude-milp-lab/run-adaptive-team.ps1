param(
  [ValidateSet('design','full','repair')][string]$Step = 'full',
  [ValidatePattern('^[0-9]{8}-[0-9]{6}-[a-f0-9]{6}$')][string]$ParentTrial,
  [string]$Pool = 'runs/tree-pools/v6'
)
$ErrorActionPreference = 'Stop'
$arguments = @('--adaptive-backend',$Step,'--team','teams/adaptive-v6.json','--output','runs/adaptive','--hard-pool',$Pool)
if ($ParentTrial) { $arguments += @('--parent-trial',$ParentTrial) }
& (Join-Path $PSScriptRoot 'run-gateway.ps1') -Mode optimize -BridgePort 0 -ClaudeArguments $arguments
exit $LASTEXITCODE
