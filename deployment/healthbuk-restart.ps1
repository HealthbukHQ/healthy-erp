# Restart the app containers so Python changes from the mounted repo are loaded.
# Usage after editing .py files (or after switching git branch).
. "$PSScriptRoot\_compose.ps1"

Invoke-HealthBukCompose restart backend queue-long queue-short scheduler
Invoke-HealthBukCompose exec -T backend bench --site frontend clear-cache
Write-Host "App containers restarted and cache cleared."
