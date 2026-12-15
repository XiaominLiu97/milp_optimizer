param([Parameter(Mandatory=$true)][ValidateSet('augment','train','select','infer','benchmark','test','seeds','report')][string]$Task,
      [Parameter(ValueFromRemainingArguments=$true)][string[]]$Options)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$imports = "v2/.deps:../wsl-packages:../TE-CCL-main"
wsl.exe -d Ubuntu-22.04 --cd $root -- env "PYTHONPATH=$imports" OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1 python3 -u -m "v2.$Task" @Options
if ($LASTEXITCODE -ne 0) { throw "v2.$Task failed" }
