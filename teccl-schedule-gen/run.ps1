param([Parameter(Mandatory=$true)][ValidateSet('generate','train','evaluate','predict','test','stress','verify','report','compare_direct')][string]$Task,
      [Parameter(ValueFromRemainingArguments=$true)][string[]]$Options)
$ErrorActionPreference = 'Stop'
$imports = "../wsl-packages:../TE-CCL-main"
wsl.exe -d Ubuntu-22.04 --cd $PSScriptRoot -- env "PYTHONPATH=$imports" OPENBLAS_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1 python3 -u "$Task.py" @Options
if ($LASTEXITCODE -ne 0) { throw "$Task failed" }
