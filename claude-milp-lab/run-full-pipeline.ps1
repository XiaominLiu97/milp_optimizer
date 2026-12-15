param([switch]$Full)
$ErrorActionPreference = 'Stop'
$active = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'teams/full-active.json') -Raw | ConvertFrom-Json
$configPath = if ($Full) { $active.full_config } else { $active.live_config }
& (Join-Path $PSScriptRoot 'run-gateway.ps1') -Mode optimize -BridgePort 0 -ClaudeArguments @(
    '--full-pipeline', '--project', $active.project, '--team', $active.team,
    '--config', $configPath, '--output', 'runs/full-pipeline'
)
exit $LASTEXITCODE
