param([ValidateRange(1024,65535)][int]$Port = 8780, [string]$PythonExecutable = '')
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$url = "http://127.0.0.1:$Port/"
try {
    $state = Invoke-RestMethod ($url + 'api/monitor/runs') -TimeoutSec 2
    if ($null -ne $state.runs -and $state.token) { Write-Output "Optimization console: $url"; return }
} catch {}
$local = Join-Path $root '.local'
New-Item -ItemType Directory -Force -Path $local | Out-Null
$runtimeFile = Join-Path $local 'exact-monitor-python.txt'
$candidates = @($PythonExecutable)
if (Test-Path -LiteralPath $runtimeFile) { $candidates += (Get-Content -LiteralPath $runtimeFile -Raw).Trim() }
$candidates += (Join-Path (Split-Path $root -Parent) '.venv\Scripts\python.exe')
$node = Get-Command node.exe -ErrorAction SilentlyContinue
if ($node) { $dependencies = Split-Path (Split-Path (Split-Path $node.Source -Parent) -Parent) -Parent; $candidates += (Join-Path $dependencies 'python\python.exe') }
$python = $null
foreach ($candidate in $candidates) {
    if ($candidate -and (Test-Path -LiteralPath $candidate -PathType Leaf)) {
        $version = & $candidate --version 2>$null
        if ($LASTEXITCODE -eq 0 -and $version -match '^Python 3\.') { $python = $candidate; break }
    }
}
if (-not $python) { throw 'Pass -PythonExecutable with a working Python 3 executable.' }
Set-Content -LiteralPath $runtimeFile -Value $python -Encoding UTF8
$process = Start-Process -FilePath $python -ArgumentList @('-m','milp_lab.exact_monitor','--port',"$Port") -WindowStyle Hidden -WorkingDirectory $root -PassThru -RedirectStandardOutput (Join-Path $local 'exact-monitor.stdout.log') -RedirectStandardError (Join-Path $local 'exact-monitor.stderr.log')
@{pid=$process.Id;url=$url;started=$process.StartTime.ToUniversalTime().ToString('o')} | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $local 'exact-monitor.json') -Encoding UTF8
for ($i=0; $i -lt 30; $i++) {
    try { $state = Invoke-RestMethod ($url + 'api/monitor/runs') -TimeoutSec 2; if ($state.token) { Write-Output "Optimization console: $url"; return } } catch {}
    if ($process.HasExited) { throw 'Console exited; check .local/exact-monitor.stderr.log' }
    Start-Sleep -Milliseconds 200
}
throw 'Console did not become ready; check .local/exact-monitor.stderr.log'
