param(
    [ValidateSet('studio', 'smoke', 'claude', 'optimize')][string]$Mode = 'studio',
    [string]$ProfilePath = (Join-Path $PSScriptRoot '.local\gateway-profile.json'),
    [string]$KeyPath = (Join-Path $PSScriptRoot '.local\gateway-key.dpapi'),
    [ValidateRange(0,256)][int]$SmokeContextKiB = 0,
    [ValidateRange(-1,65535)][int]$BridgePort = -1,
    [Parameter(ValueFromRemainingArguments = $true)][string[]]$ClaudeArguments
)
$ErrorActionPreference = 'Stop'
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$profile = Get-Content -LiteralPath $ProfilePath -Raw -Encoding UTF8 | ConvertFrom-Json
if ($BridgePort -ge 0) { $profile.bridge_port = $BridgePort }
$distribution = if ($profile.distribution) { [string]$profile.distribution } else { 'Ubuntu-22.04' }
$linuxProject = & wsl.exe -d $distribution -- wslpath -a $PSScriptRoot.Replace('\', '/')
if ($LASTEXITCODE -ne 0 -or -not $linuxProject) { throw 'Could not resolve the WSL project directory.' }
$linuxProject = $linuxProject.Trim()
$secureKey = (Get-Content -LiteralPath $KeyPath -Raw -Encoding UTF8).Trim() | ConvertTo-SecureString
$pointer = [IntPtr]::Zero
$bootstrap = $null
$plainKey = $null
try {
    $pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secureKey)
    $plainKey = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer)
    $bootstrap = @{ profile = $profile; api_key = $plainKey } | ConvertTo-Json -Depth 8 -Compress
    # Bootstrap is piped to WSL stdin. It is never interpolated into a command line.
    $bootstrap | & wsl.exe -d $distribution --cd $linuxProject -- "$linuxProject/.venv-linux/bin/python" -m milp_lab.launcher --smoke-context-kib $SmokeContextKiB $Mode @ClaudeArguments
    $exitCode = $LASTEXITCODE
} finally {
    if ($pointer -ne [IntPtr]::Zero) { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer) }
    $plainKey = $null
    $bootstrap = $null
    if ($secureKey) { $secureKey.Dispose() }
}
exit $exitCode
