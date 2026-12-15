param(
    [ValidateSet('mesh_allgather', 'mesh_alltoall', 'mesh_total_demand', 'ndv2_allgather', 'ndv2_upstream_slow')]
    [string]$Case = 'mesh_allgather'
)
$ErrorActionPreference = 'Stop'
if ($Case -eq 'ndv2_allgather') { $Case = 'ndv2_upstream_slow' }
wsl -d Ubuntu-22.04 --cd $PSScriptRoot -- env PYTHONPATH=/mnt/d/teccl/wsl-packages "TECCL_SCIP_OUTPUT=results/$Case" python3 -m teccl solve -i "scip_inputs/$Case.json"
if ($LASTEXITCODE -ne 0) { throw "SCIP run failed with exit code $LASTEXITCODE" }

