param(
    [Parameter(Mandatory = $true)][string]$BaseUrl,
    [Parameter(Mandatory = $true)][string]$Model,
    [string]$Distribution = 'Ubuntu-22.04',
    [ValidateRange(1, 65535)][int]$BridgePort = 4000,
    [ValidateRange(1, 65535)][int]$StudioPort = 8765
)
$ErrorActionPreference = 'Stop'
$parsed = $null
if (-not [Uri]::TryCreate($BaseUrl, [UriKind]::Absolute, [ref]$parsed) -or
    $parsed.Scheme -notin @('https', 'http') -or $parsed.UserInfo -or $parsed.Query -or $parsed.Fragment) {
    throw 'BaseUrl must be an HTTP(S) API base URL without credentials, query, or fragment.'
}
if (-not $Model.Trim() -or $Model -match '[\x00-\x1f]') { throw 'Model is required and cannot contain control characters.' }
if ($BridgePort -eq $StudioPort) { throw 'BridgePort and StudioPort must differ.' }
$localDirectory = Join-Path $PSScriptRoot '.local'
New-Item -ItemType Directory -Path $localDirectory -Force | Out-Null
$secureKey = Read-Host 'Upstream API key (stored with Windows DPAPI; input is hidden)' -AsSecureString
try {
    if ($secureKey.Length -eq 0) { throw 'API key cannot be empty.' }
    $secureKey | ConvertFrom-SecureString | Set-Content -LiteralPath (Join-Path $localDirectory 'gateway-key.dpapi') -Encoding UTF8
    @{ base_url = $BaseUrl.TrimEnd('/'); model = $Model.Trim(); distribution = $Distribution;
       bridge_port = $BridgePort; studio_port = $StudioPort } | ConvertTo-Json |
        Set-Content -LiteralPath (Join-Path $localDirectory 'gateway-profile.json') -Encoding UTF8
} finally {
    $secureKey.Dispose()
}
Write-Output 'Saved local gateway profile and a Windows-user-bound encrypted credential.'
