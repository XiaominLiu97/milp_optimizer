param([Parameter(Mandatory=$true)][ValidateSet('train','select','bench','report','audit','pipeline','test','one_step')][string]$Task,
      [Parameter(ValueFromRemainingArguments=$true)][string[]]$Options)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$imports = "v3/.deps:v2/.deps:../wsl-packages:../TE-CCL-main:fmip_ref:fmip_paper/.deps"
wsl.exe -d Ubuntu-22.04 --cd $root -- env "PYTHONPATH=$imports" OPENBLAS_NUM_THREADS=1 MALLOC_ARENA_MAX=2 ONEDNN_PRIMITIVE_CACHE_CAPACITY=32 PYTHONDONTWRITEBYTECODE=1 python3 -u -m "fmip_paper.$Task" @Options
if ($LASTEXITCODE -ne 0) { throw "fmip_paper.$Task failed" }
