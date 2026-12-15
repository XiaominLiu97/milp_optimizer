[CmdletBinding()]
param([ValidateRange(5, 120)][int]$ReadyTimeoutSeconds = 45)

$ErrorActionPreference = 'Stop'
$profilePath = Join-Path $PSScriptRoot '.local\gateway-profile.json'
$keyPath = Join-Path $PSScriptRoot '.local\gateway-key.dpapi'
$launcherPath = Join-Path $PSScriptRoot 'run-gateway.ps1'
foreach ($requiredPath in @($profilePath, $keyPath, $launcherPath)) {
    if (-not (Test-Path -LiteralPath $requiredPath -PathType Leaf)) {
        throw "Missing startup file: $requiredPath"
    }
}
$gatewayProfile = Get-Content -LiteralPath $profilePath -Raw -Encoding UTF8 | ConvertFrom-Json
$studioPort = if ($null -ne $gatewayProfile.studio_port) { [int]$gatewayProfile.studio_port } else { 8765 }
if ($studioPort -lt 1 -or $studioPort -gt 65535) { throw 'studio_port must be between 1 and 65535.' }
$studioUrl = "http://127.0.0.1:$studioPort/"
$localDirectory = Join-Path $PSScriptRoot '.local'
$statePath = Join-Path $localDirectory 'studio-background.json'
$stdoutPath = Join-Path $localDirectory 'studio-background.stdout.log'
$stderrPath = Join-Path $localDirectory 'studio-background.stderr.log'

function Test-StudioReady {
    try {
        $state = Invoke-RestMethod -Uri ($studioUrl + 'api/state') -TimeoutSec 2
        return ($state.team.version -eq 1 -and $null -ne $state.config -and $null -ne $state.runs)
    } catch { return $false }
}

# Serialize simultaneous clicks. No scheduled task, login item, or machine-wide service is installed.
$startupMutex = [Threading.Mutex]::new($false, "Local\MILPLab-Studio-$studioPort")
$ownsMutex = $false
try {
    try { $ownsMutex = $startupMutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $ownsMutex = $true }
    if (-not $ownsMutex) { throw 'Studio startup is already in progress. Try again shortly.' }
    if (Test-StudioReady) {
        Write-Output "Studio is already running: $studioUrl"
        return
    }
    $background = $null
    # Reuse an earlier launch that is still warming up; PID alone is not sufficient.
    if (Test-Path -LiteralPath $statePath -PathType Leaf) {
        try {
            $saved = Get-Content -LiteralPath $statePath -Raw -Encoding UTF8 | ConvertFrom-Json
            $existing = Get-Process -Id ([int]$saved.pid) -ErrorAction Stop
            if ($saved.project -eq $PSScriptRoot -and
                $existing.StartTime.ToUniversalTime().ToString('o') -eq $saved.started_utc -and
                $existing.Path -eq $saved.executable) { $background = $existing }
        } catch { $background = $null }
    }
    if ($null -eq $background) {
        $shellCommand = Get-Command pwsh.exe -ErrorAction SilentlyContinue
        $shellPath = if ($shellCommand) { $shellCommand.Source } else { Join-Path $PSHOME 'powershell.exe' }
        # -File arguments contain no credentials. The existing launcher decrypts DPAPI locally
        # and sends its private bootstrap to WSL over stdin.
        $background = Start-Process -FilePath $shellPath -ArgumentList @(
            '-NoProfile', '-NonInteractive', '-File', ('"' + $launcherPath + '"'), 'studio'
        ) -WindowStyle Hidden -WorkingDirectory $PSScriptRoot `
          -RedirectStandardOutput $stdoutPath -RedirectStandardError $stderrPath -PassThru
        @{pid = $background.Id; started_utc = $background.StartTime.ToUniversalTime().ToString('o');
          executable = $shellPath; project = $PSScriptRoot; url = $studioUrl} |
            ConvertTo-Json | Set-Content -LiteralPath $statePath -Encoding UTF8
    }
    $timer = [Diagnostics.Stopwatch]::StartNew()
    do {
        if (Test-StudioReady) {
            Write-Output "Studio is running in the background: $studioUrl"
            Write-Output "Background PID: $($background.Id)"
            Write-Output "Logs: $stdoutPath ; $stderrPath"
            return
        }
        $background.Refresh()
        if ($background.HasExited) { throw "Studio startup exited. Check $stderrPath and $stdoutPath" }
        Start-Sleep -Milliseconds 300
    } while ($timer.Elapsed.TotalSeconds -lt $ReadyTimeoutSeconds)
    throw "Studio did not become ready within $ReadyTimeoutSeconds seconds. Check $stderrPath and $stdoutPath; an existing startup will be reused on retry."
} finally {
    if ($ownsMutex) { $startupMutex.ReleaseMutex() }
    $startupMutex.Dispose()
}
