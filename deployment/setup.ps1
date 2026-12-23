# One-time setup: creates .env, clones frappe_docker if it is missing,
# and starts the stack.
#
#   .\setup.ps1              # set up and start
#   .\setup.ps1 -SkipStart   # set up only
param([switch]$SkipStart)

. "$PSScriptRoot\_compose.ps1"

$frappeDocker = Get-FrappeDockerDir
if (-not (Test-Path (Join-Path $frappeDocker "pwd.yml"))) {
    Write-Host "frappe_docker not found at '$frappeDocker' - cloning upstream..."
    New-Item -ItemType Directory -Force (Split-Path -Parent $frappeDocker) | Out-Null
    git clone --depth 1 https://github.com/frappe/frappe_docker.git $frappeDocker
    if ($LASTEXITCODE -ne 0) { throw "git clone of frappe_docker failed." }
}

if (-not (Test-Path $EnvFile)) {
    Copy-Item (Join-Path $PSScriptRoot ".env.example") $EnvFile
    Set-HealthBukSetting "HEALTHBUK_APP_PATH" ((Split-Path -Parent $PSScriptRoot) -replace '\\', '/')
    Set-HealthBukSetting "FRAPPE_DOCKER_DIR" ($frappeDocker -replace '\\', '/')
    Write-Host "Created $EnvFile"
}

if ($SkipStart) {
    Write-Host "Setup finished. Start with: .\healthbuk-up.ps1"
} else {
    & "$PSScriptRoot\healthbuk-up.ps1"
}
