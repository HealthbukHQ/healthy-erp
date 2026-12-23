<#
.SYNOPSIS
    Set the friendly URL and port for the HealthBuk ERP stack.

.DESCRIPTION
    - Adds/updates an entry in the Windows hosts file so the URL works on this PC.
    - Sets the published port of the stack (stored in .env, applied by recreating the frontend).
    - Opens the port in Windows Firewall so other PCs on the LAN can connect.
    The script asks for Administrator rights itself (UAC prompt).

.PARAMETER Url
    The hostname to use, e.g. healthbuk.local (a scheme like http:// is accepted and stripped).

.PARAMETER Port
    The port to serve on. Default: the value already configured (8080 on a fresh setup).

.EXAMPLE
    .\healthbuk-set-url.ps1 -Url healthbuk.local -Port 8080

.EXAMPLE
    .\healthbuk-set-url.ps1 -Url erp.healthbuk.local -Port 9090
#>
param(
    [Parameter(Mandatory = $true)]
    [string]$Url,
    [int]$Port = 0,
    [switch]$NoFirewall,
    [string]$HostsPath = "$env:SystemRoot\System32\drivers\etc\hosts",
    [switch]$NoElevate
)

. "$PSScriptRoot\_compose.ps1"

# ---------- normalize the URL to a hostname ----------
$Url = $Url.Trim()
$Url = $Url -replace '^https?://', ''   # strip scheme
$Url = $Url -replace '/.*$', ''         # strip path
$Url = $Url -replace ':\d+$', ''        # strip port
if ($Url -notmatch '^[a-zA-Z0-9]([a-zA-Z0-9.-]*[a-zA-Z0-9])?$') {
    throw "Invalid URL/hostname '$Url'. Use something like healthbuk.local"
}

# ---------- default port: keep what is configured ----------
if ($Port -eq 0) {
    $Port = [int](Get-HealthBukSetting "HEALTHBUK_PORT" "8080")
}
if ($Port -lt 1 -or $Port -gt 65535) { throw "Invalid port $Port." }

# ---------- request Administrator rights ----------
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin -and -not $NoElevate) {
    $argList = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$PSCommandPath`"",
                 "-Url", "`"$Url`"", "-Port", "$Port")
    if ($NoFirewall) { $argList += "-NoFirewall" }
    Write-Host "Requesting Administrator rights (UAC)..."
    Start-Process powershell.exe -Verb RunAs -ArgumentList $argList
    exit
}

# ---------- hosts file ----------
$isIpOrLocalhost = $Url -match '^\d{1,3}(\.\d{1,3}){3}$' -or $Url -eq 'localhost'
if ($isIpOrLocalhost) {
    Write-Host "Hosts: '$Url' is an IP/localhost, no hosts entry needed."
} else {
    $lines = @()
    if (Test-Path $HostsPath) { $lines = @(Get-Content $HostsPath) }
    $pattern = "^\s*(\d{1,3}(\.\d{1,3}){3}|::1)\s+$([regex]::Escape($Url))(\s|$)"
    $kept = @($lines | Where-Object { $_ -notmatch $pattern })
    $kept += "127.0.0.1`t$Url"
    Set-Content -Path $HostsPath -Value $kept -Encoding ASCII
    ipconfig /flushdns | Out-Null
    Write-Host "Hosts: 127.0.0.1 -> $Url"
}

# ---------- port -> .env ----------
Set-HealthBukSetting "HEALTHBUK_PORT" $Port
Write-Host "Port: $Port (saved in .env)"

# ---------- firewall ----------
if (-not $NoFirewall -and -not $isIpOrLocalhost) {
    $ruleName = "HealthBuk ERP ($Port)"
    if (-not (Get-NetFirewallRule -DisplayName $ruleName -ErrorAction SilentlyContinue)) {
        New-NetFirewallRule -DisplayName $ruleName -Direction Inbound -Protocol TCP `
            -LocalPort $Port -Action Allow | Out-Null
        Write-Host "Firewall: opened inbound TCP $Port"
    } else {
        Write-Host "Firewall: rule for TCP $Port already exists"
    }
}

# ---------- apply the port to the running stack ----------
if (Test-DockerEngine) {
    Invoke-HealthBukCompose up -d frontend
} else {
    Write-Host "Docker is not running - the port will be applied on next start."
}

Write-Host ""
Write-Host "On this PC:    http://${Url}:${Port}"
if (-not $isIpOrLocalhost) {
    $ip = (Get-NetIPAddress -AddressFamily IPv4 |
        Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' -and $_.PrefixOrigin -ne 'WellKnown' } |
        Select-Object -First 1).IPAddress
    if ($ip) { Write-Host "Other PCs:     http://${ip}:${Port}  (or add '$Url -> $ip' to their hosts/DNS)" }
}
