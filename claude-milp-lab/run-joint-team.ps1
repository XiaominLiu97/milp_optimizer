param([switch]$Extended,
      [ValidatePattern('^[0-9]{8}-[0-9]{6}-[a-f0-9]{6}$')][string]$RegionsFrom,
      [ValidatePattern('^[0-9]{8}-[0-9]{6}-[a-f0-9]{6}$')][string]$MergeWith)
$ErrorActionPreference = 'Stop'
if ($MergeWith -and !$RegionsFrom) { throw 'Specify -RegionsFrom with the original team run ID' }
if ($RegionsFrom) {
    if ($Extended) { throw 'Select either -Extended or -RegionsFrom' }
    $root = '/mnt/' + $PSScriptRoot.Substring(0,1).ToLowerInvariant() + '/' + $PSScriptRoot.Substring(3).Replace('\','/')
    if ($MergeWith) {
        & wsl.exe -d Ubuntu-22.04 --cd $root -- .venv-linux/bin/python -m milp_lab.joint_portfolio "runs/joint/$RegionsFrom" "runs/joint/$MergeWith"
    } else {
        & wsl.exe -d Ubuntu-22.04 --cd $root -- .venv-linux/bin/python -m milp_lab.joint_regions "runs/joint/$RegionsFrom"
    }
    exit $LASTEXITCODE
}
$arguments = @('--joint','--team','teams/joint-v2.json','--output','runs/joint')
if ($Extended) { $arguments += '--extended' }
& (Join-Path $PSScriptRoot 'run-gateway.ps1') -Mode optimize -BridgePort 0 -ClaudeArguments $arguments
exit $LASTEXITCODE
