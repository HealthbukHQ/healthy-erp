# Stop the HealthBuk ERP stack. Data and configuration are kept.
# (No -v on purpose: -v would delete the volumes with the site + database.)
. "$PSScriptRoot\_compose.ps1"

Invoke-HealthBukCompose down
Write-Host "Stack stopped. Your site and database are still in the Docker volumes."
