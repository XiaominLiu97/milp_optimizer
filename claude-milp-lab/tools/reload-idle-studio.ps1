# One-shot gateway upgrade for the local Studio started by start-studio.ps1.
param([Parameter(Mandatory=$true)][int]$OriginalLauncherPid)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
Set-Location -LiteralPath $root
$stateFile = Join-Path $root '.local/studio-background.json'
$record = Get-Content -Raw -LiteralPath $stateFile | ConvertFrom-Json
if ($record.project -ne $root -or $record.pid -ne $OriginalLauncherPid) { throw 'Launcher has changed' }
$profileData = Get-Content -Raw '.local/gateway-profile.json' | ConvertFrom-Json
$distribution = if ($profileData.distribution) { $profileData.distribution } else { 'Ubuntu-22.04' }
$deadline = [DateTime]::UtcNow.AddHours(12)
while ([DateTime]::UtcNow -lt $deadline) {
    $nowRecord = Get-Content -Raw -LiteralPath $stateFile | ConvertFrom-Json
    if ($nowRecord.pid -ne $OriginalLauncherPid -or $nowRecord.started_utc -ne $record.started_utc) {
        Write-Output 'Launcher already replaced; no action'; return
    }
    $state = Invoke-RestMethod -Uri ($record.url.TrimEnd('/') + '/api/state') -TimeoutSec 8
    if (@($state.runs | Where-Object status -in @('queued','running','stopping')).Count -eq 0) { break }
    if (-not $announced) { Write-Output 'Waiting for Studio experiments to finish'; $announced = $true }
    Start-Sleep -Seconds 10
}
if ([DateTime]::UtcNow -ge $deadline) { throw 'Studio remained busy; no restart performed' }
$linuxRoot = (& wsl.exe -d $distribution -- wslpath -a $root.Replace('\','/')).Trim()
if ($LASTEXITCODE -ne 0 -or -not $linuxRoot) { throw 'Could not resolve WSL path' }
@'
import json, os, signal, sys, time, urllib.request
from pathlib import Path
root=Path.cwd().resolve()
matches=[]
for p in Path('/proc').iterdir():
    if not p.name.isdigit(): continue
    try:
        args=(p/'cmdline').read_bytes().rstrip(b'\0').split(b'\0')
        if args[1:]==[b'-m',b'milp_lab.launcher',b'studio'] and (p/'cwd').resolve()==root: matches.append(p)
    except OSError: pass
if len(matches)!=1: sys.exit('No unique local Studio launcher')
state=json.load(urllib.request.urlopen(sys.argv[1].rstrip('/')+'/api/state',timeout=5))
if any(j['status'] in ('queued','running','stopping') for j in state['runs']): sys.exit('Studio busy again')
p=matches[0]
os.kill(int(p.name),signal.SIGTERM)
for _ in range(100):
    if not p.exists(): break
    time.sleep(.1)
else: sys.exit('Previous launcher still exiting')
'@ | wsl.exe -d $distribution --cd $linuxRoot -- .venv-linux/bin/python - $record.url
if ($LASTEXITCODE -ne 0) { throw 'Idle reload was not completed' }
Wait-Process -Id $OriginalLauncherPid -Timeout 15 -ErrorAction SilentlyContinue
& (Join-Path $root 'start-studio.ps1')
$state = Invoke-RestMethod -Uri ($record.url.TrimEnd('/') + '/api/state') -TimeoutSec 8
if (-not $state.readiness.claude_available -or -not $state.readiness.credential_configured) { throw 'Studio not ready' }
Write-Output 'Reloaded; Studio reports Claude and gateway ready'
