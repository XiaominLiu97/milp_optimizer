param(
  [ValidateSet('design','full')][string]$Step = 'full',
  [ValidatePattern('^[0-9]{8}-[0-9]{6}-[a-f0-9]{6}$')][string]$ParentTrial,
  [string]$Pool = 'runs/hard-pools/20261214-v5'
)
$ErrorActionPreference = 'Stop'
$arguments = @('--hard-backend',$Step,'--team','teams/backend-v5.json','--output','runs/hard-backend','--hard-pool',$Pool)
if ($ParentTrial) { $arguments += @('--parent-trial',$ParentTrial) }
& (Join-Path $PSScriptRoot 'run-gateway.ps1') -Mode optimize -BridgePort 0 -ClaudeArguments $arguments
exit $LASTEXITCODE
