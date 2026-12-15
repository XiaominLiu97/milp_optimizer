[CmdletBinding()]
param()
$ErrorActionPreference='Stop'
function Test-ProjectStudio([int]$Port){
    try {
        $s=Invoke-RestMethod -Uri ("http://127.0.0.1:"+$Port+"/api/state") -TimeoutSec 2
        return ($s.team.version -eq 1 -and $null -ne $s.runs -and $null -ne $s.config)
    }catch{return $false}
}
foreach($n in 8766,8765){
    if(Test-ProjectStudio $n){Write-Output "Studio http://127.0.0.1:$n/#runs";return}
}
try {
    & (Join-Path $PSScriptRoot 'start-studio.ps1') -ReadyTimeoutSeconds 6
}catch{
    # The WSL service can already be healthy while the native Windows relay is stale.
    Write-Verbose $_.Exception.Message
}
if(Test-ProjectStudio 8765){Write-Output 'Studio http://127.0.0.1:8765/#runs';return}
if(-not (Get-NetTCPConnection -LocalPort 8766 -State Listen -ErrorAction SilentlyContinue)){
    $python=Join-Path (Split-Path $PSScriptRoot) '.venv\Scripts\python.exe'
    if(-not (Test-Path -LiteralPath $python -PathType Leaf)){throw "Missing local Windows Python: $python"}
    $relay=Join-Path $PSScriptRoot 'tools\studio_loopback.py'
    Start-Process -FilePath $python -ArgumentList @('-B',('"'+$relay+'"'),'8766') -WindowStyle Hidden -WorkingDirectory $PSScriptRoot
}
for($i=0;$i -lt 8;$i++){
    if(Test-ProjectStudio 8766){Write-Output 'Studio http://127.0.0.1:8766/#runs';return}
    Start-Sleep -Milliseconds 500
}
throw 'Could not verify either local Studio endpoint. Existing processes were left running.'
