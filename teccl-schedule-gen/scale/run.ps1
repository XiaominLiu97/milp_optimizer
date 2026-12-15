param([Parameter(Mandatory=$true)][ValidateSet('milp','bench','certify','report','verify','multi','multi_report')][string]$Task,
      [Parameter(ValueFromRemainingArguments=$true)][string[]]$Options)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$imports = "v3/.deps:v2/.deps:../wsl-packages:../TE-CCL-main"
wsl.exe -d Ubuntu-22.04 --cd $root -- env "PYTHONPATH=$imports" OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1 python3 -u -m "scale.$Task" @Options
if ($LASTEXITCODE -ne 0) { throw "scale.$Task failed" }
