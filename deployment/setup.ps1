# One-time setup: creates .env, clones frappe_docker if it is missing,
# and starts the stack.
#
#   .\setup.ps1              # set up and start
#   .\setup.ps1 -SkipStart   # set up only
param([switch]$SkipStart)

. "$PSScriptRoot\_compose.ps1"

$frappeDocker = Get-FrappeDockerDir
if (-not (Test-Path (Join-Path $frappeDocker "pwd.yml"))) {
    New-Item -ItemType Directory -Force (Split-Path -Parent $frappeDocker) | Out-Null
    Write-Host "frappe_docker not found at '$frappeDocker' - fetching upstream..."
    if (Get-Command git -ErrorAction SilentlyContinue) {
        git clone --depth 1 https://github.com/frappe/frappe_docker.git $frappeDocker
        if ($LASTEXITCODE -ne 0) { throw "git clone of frappe_docker failed." }
    } else {
        # Client machines without git: download the upstream ZIP instead.
        try {
            $zip = Join-Path $env:TEMP "frappe_docker.zip"
            $extract = Join-Path $env:TEMP "frappe_docker_zip"
            Invoke-WebRequest -Uri "https://github.com/frappe/frappe_docker/archive/refs/heads/main.zip" -OutFile $zip
            Remove-Item $extract -Recurse -Force -ErrorAction SilentlyContinue
            Expand-Archive -Path $zip -DestinationPath $extract
            $inner = Get-ChildItem $extract -Directory | Select-Object -First 1
            Move-Item $inner.FullName $frappeDocker
        } catch {
            throw "Could not download frappe_docker (no git, no internet?). Extract a frappe_docker ZIP into '$frappeDocker' manually and run this again."
        }
    }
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
