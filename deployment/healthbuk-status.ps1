# Show the status of all HealthBuk ERP containers.
. "$PSScriptRoot\_compose.ps1"

Invoke-HealthBukCompose ps
