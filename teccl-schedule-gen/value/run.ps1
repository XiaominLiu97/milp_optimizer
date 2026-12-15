param([Parameter(Mandatory=$true)][ValidateSet('critic','validate','test','search','benchmark','report','seeds','guard','audit')][string]$Task,
      [Parameter(ValueFromRemainingArguments=$true)][string[]]$Options)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$imports = "v3/.deps:v2/.deps:../wsl-packages:../TE-CCL-main"
wsl.exe -d Ubuntu-22.04 --cd $root -- env "PYTHONPATH=$imports" OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1 python3 -u -m "value.$Task" @Options
if ($LASTEXITCODE -ne 0) { throw "value.$Task failed" }
