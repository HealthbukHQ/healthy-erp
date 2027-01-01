# Shared helper for the CashBuk deployment scripts. Dot-source it:
#   . "$PSScriptRoot\_compose.ps1"
#
# Settings live in .env next to this file:
#   CASHBUK_PORT       port the ERP is published on (default 8080)
#   CASHBUK_APP_PATH   where the healthy-erp checkout is (this repo)
#   FRAPPE_DOCKER_DIR    where the upstream frappe_docker checkout is
#                        (default: two levels above this folder, sibling of healthy-erp)

$ErrorActionPreference = "Stop"
$DeploymentDir = $PSScriptRoot
$EnvFile = Join-Path $DeploymentDir ".env"

function Get-CashBukSetting {
    param([string]$Name, [string]$Default = "")
    if (-not (Test-Path $EnvFile)) { return $Default }
    $match = Get-Content $EnvFile | Select-String -Pattern "^$([regex]::Escape($Name))=(.*)$" | Select-Object -First 1
    if ($match) { return $match.Matches[0].Groups[1].Value }
    # Back-compat for older local .env files (deployment only).
    $legacy = $Name -replace '^CASHBUK_', 'HEALTHBUK_'
    if ($legacy -ne $Name) {
        $legacyMatch = Get-Content $EnvFile | Select-String -Pattern "^$([regex]::Escape($legacy))=(.*)$" | Select-Object -First 1
        if ($legacyMatch) { return $legacyMatch.Matches[0].Groups[1].Value }
    }
    return $Default
}

function Set-CashBukSetting {
    param([string]$Name, [string]$Value)
    $lines = @()
    if (Test-Path $EnvFile) { $lines = @(Get-Content $EnvFile) }
    if (@($lines | Select-String -Pattern "^$([regex]::Escape($Name))=").Count -gt 0) {
        $lines = @($lines -replace "^$([regex]::Escape($Name))=.*", "$Name=$Value")
    } else {
        $lines += "$Name=$Value"
    }
    Set-Content -Path $EnvFile -Value $lines -Encoding ASCII
}

function Get-FrappeDockerDir {
    $dir = Get-CashBukSetting "FRAPPE_DOCKER_DIR" ""
    if ($dir) { return $dir }
    return (Join-Path (Split-Path -Parent (Split-Path -Parent $DeploymentDir)) "frappe_docker")
}

# Runs: docker compose (pwd.yml from frappe_docker + compose.local.yml from here)
# Usage: Invoke-CashBukCompose up -d
function Invoke-CashBukCompose {
    $frappeDocker = Get-FrappeDockerDir
    $pwdFile = Join-Path $frappeDocker "pwd.yml"
    if (-not (Test-Path $pwdFile)) {
        throw "frappe_docker not found at '$frappeDocker'. Run .\setup.ps1 first, or set FRAPPE_DOCKER_DIR in .env."
    }
    $composeArgs = @("compose", "--project-directory", $frappeDocker, "--env-file", $EnvFile,
                     "-f", $pwdFile, "-f", (Join-Path $DeploymentDir "compose.local.yml")) + $args
    & docker @composeArgs
}

function Test-DockerEngine {
    try {
        docker info *> $null
        return ($LASTEXITCODE -eq 0)
    } catch {
        return $false
    }
}

function Start-DockerDesktopIfNeeded {
    if (Test-DockerEngine) { return }
    $dockerDesktop = "C:\Program Files\Docker\Docker\Docker Desktop.exe"
    if (Test-Path $dockerDesktop) {
        Write-Host "Starting Docker Desktop..."
        Start-Process $dockerDesktop
    }
    Write-Host "Waiting for the Docker engine..."
    $deadline = (Get-Date).AddMinutes(5)
    while (-not (Test-DockerEngine) -and (Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 5
    }
    if (-not (Test-DockerEngine)) {
        throw "Docker engine did not become available within 5 minutes. Is Docker Desktop installed?"
    }
}
