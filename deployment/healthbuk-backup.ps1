# Back up the site (database + files) and copy the backup to .\backups on the host.
. "$PSScriptRoot\_compose.ps1"

Invoke-HealthBukCompose exec -T backend bench --site frontend backup --with-files
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$dest = Join-Path $PSScriptRoot "backups"
New-Item -ItemType Directory -Force $dest | Out-Null
$cid = Invoke-HealthBukCompose ps -q backend | Select-Object -First 1
if (-not $cid) { throw "The backend container is not running." }
docker cp "${cid}:/home/frappe/frappe-bench/sites/frontend/private/backups/." $dest

Write-Host "Backup copied to $dest :"
Get-ChildItem $dest | Sort-Object LastWriteTime -Descending | Select-Object -First 6 Name, Length, LastWriteTime
