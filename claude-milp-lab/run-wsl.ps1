param([Parameter(ValueFromRemainingArguments = $true)][string[]]$LabArguments)
$ErrorActionPreference = 'Stop'
if (-not $LabArguments) { $LabArguments = @('doctor') }
$windowsProject = $PSScriptRoot.Replace('\', '/')
$convertedPath = & wsl.exe -d Ubuntu-22.04 -- wslpath -a $windowsProject
if ($LASTEXITCODE -ne 0 -or -not $convertedPath) { throw 'Could not resolve the WSL project directory.' }
$linuxProject = $convertedPath.Trim()
& wsl.exe -d Ubuntu-22.04 --cd $linuxProject -- "$linuxProject/.venv-linux/bin/python" -m milp_lab @LabArguments
exit $LASTEXITCODE
