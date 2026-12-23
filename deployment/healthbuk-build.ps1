# Rebuild frontend assets (JS/CSS) from the mounted repo.
# Needed after changing .js/.css/.scss files. Takes a few minutes.
. "$PSScriptRoot\_compose.ps1"

# node lives under nvm and is only on PATH through the container entrypoint,
# so we add it manually for this exec.
Invoke-HealthBukCompose exec -T backend bash -lc 'export PATH=$(ls -d /home/frappe/.nvm/versions/node/*/bin | tail -1):$PATH; bench build --app erpnext'
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Invoke-HealthBukCompose exec -T backend bench --site frontend clear-cache
Write-Host "Assets rebuilt. Hard-refresh the browser (Ctrl+Shift+R)."
