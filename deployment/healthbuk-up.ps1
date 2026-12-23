# Start (or resume) the HealthBuk ERP stack. Safe to run any time.
# Starts Docker Desktop first if the Docker engine is not available.
. "$PSScriptRoot\_compose.ps1"

Start-DockerDesktopIfNeeded

Invoke-HealthBukCompose up -d
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

# nginx resolves "backend" once at startup - after a backend recreation it would
# keep proxying to the old IP and return 502, so always restart the frontend.
Invoke-HealthBukCompose restart frontend | Out-Null

$port = Get-HealthBukSetting "HEALTHBUK_PORT" "8080"
Write-Host ""
Write-Host "HealthBuk ERP is running:"
Write-Host "  http://localhost:$port"
Write-Host "  login: Administrator / admin"
