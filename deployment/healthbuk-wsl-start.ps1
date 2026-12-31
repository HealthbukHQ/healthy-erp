# Start HealthBuk native bench in WSL (no Docker).
# Registered as a Scheduled Task "HealthBuk WSL Bench"; safe to run manually.
$wsl = "$env:SystemRoot\System32\wsl.exe"
if (-not (Test-Path $wsl)) { exit 0 }
& $wsl -d Ubuntu -u matrixme -- bash -lc "cd /home/matrixme/frappe-bench && /usr/bin/tmux has-session -t bench 2>/dev/null || /usr/bin/tmux new-session -d -s bench '/home/matrixme/.local/bin/bench start'"
