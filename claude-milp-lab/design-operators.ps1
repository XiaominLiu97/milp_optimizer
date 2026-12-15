$ErrorActionPreference = 'Stop'
& (Join-Path $PSScriptRoot 'run-gateway.ps1') -Mode optimize -BridgePort 0 -ClaudeArguments @('--operator-design','--team','teams/operators-v3.json','--output','runs/operators')
exit $LASTEXITCODE
