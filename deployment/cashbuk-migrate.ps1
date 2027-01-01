# Run database migrations for the site (needed after git pull / DocType JSON changes).
. "$PSScriptRoot\_compose.ps1"

Invoke-CashBukCompose exec -T backend bench --site frontend migrate
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Invoke-CashBukCompose exec -T backend bench --site frontend clear-cache
Write-Host "Migration finished."
