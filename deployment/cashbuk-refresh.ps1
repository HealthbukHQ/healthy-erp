# Apply CashBuk code changes to the running local stack from Windows.
# Usage:
#   .\cashbuk-refresh.ps1           # restart, migrate, clear cache
#   .\cashbuk-refresh.ps1 -Fast     # restart and clear cache only
param([switch]$Fast)

$ErrorActionPreference = "Stop"
$script = (Join-Path $PSScriptRoot "cashbuk-refresh.sh").Replace("\", "/")
$wslScript = (& wsl.exe wslpath -a "$script").Trim()
if (-not $wslScript) {
    throw "Could not resolve the script path in WSL."
}

$scriptArgs = @()
if ($Fast) { $scriptArgs += "--fast" }

& wsl.exe -e bash $wslScript @scriptArgs
exit $LASTEXITCODE
