param([switch]$Full, [string]$Project = '')
$ErrorActionPreference = 'Stop'
$active = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'teams/exact-active.json') -Raw | ConvertFrom-Json
if (-not $Project) { $Project = $active.project }
$configPath = if ($Full) { $active.full_config } else { $active.live_config }
# The gateway launcher decrypts only inside its process and pipes bootstrap over stdin.
# Port 0 keeps this bounded experiment independent of an already running Studio.
& (Join-Path $PSScriptRoot 'run-gateway.ps1') -Mode optimize -BridgePort 0 -ClaudeArguments @(
    '--project', $Project,
    '--team', $active.team,
    '--config', $configPath,
    '--output', 'runs/exact-team'
)
exit $LASTEXITCODE
