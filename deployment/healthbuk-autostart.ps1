<#
.SYNOPSIS
    Start the HealthBuk ERP stack automatically when you log in to Windows.

.DESCRIPTION
    Creates (or removes) a Windows Scheduled Task named "HealthBuk ERP" that runs
    healthbuk-up.ps1 one minute after you log on. The task starts Docker Desktop
    if it is not running (healthbuk-up.ps1 handles that) and then starts the stack.

    Registering a scheduled task needs Administrator rights - the script
    requests them itself (UAC prompt).

.PARAMETER Enable
    Create/enable the autostart task.

.PARAMETER Disable
    Remove the autostart task.

.EXAMPLE
    .\healthbuk-autostart.ps1 -Enable

.EXAMPLE
    .\healthbuk-autostart.ps1 -Disable   # turn it off again
#>
param(
    [switch]$Enable,
    [switch]$Disable,
    [switch]$NoElevate
)

$TaskName = "HealthBuk ERP"
$ErrorActionPreference = "Stop"

$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin -and -not $NoElevate -and ($Enable -or $Disable)) {
    $argList = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$PSCommandPath`"")
    if ($Enable) { $argList += "-Enable" }
    if ($Disable) { $argList += "-Disable" }
    Write-Host "Requesting Administrator rights (UAC)..."
    Start-Process powershell.exe -Verb RunAs -ArgumentList $argList
    exit
}

if ($Disable) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Host "Autostart removed ('$TaskName')."
    exit
}

$task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue

if (-not $Enable) {
    if ($task) {
        $info = Get-ScheduledTaskInfo -TaskName $TaskName
        Write-Host "Autostart: ENABLED (task '$TaskName', state: $($task.State))"
        Write-Host "Last run: $($info.LastRunTime)  Last result: $($info.LastTaskResult)"
    } else {
        Write-Host "Autostart: not configured. Enable with: .\healthbuk-autostart.ps1 -Enable"
    }
    exit
}

$action = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$PSScriptRoot\healthbuk-up.ps1`""
$trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$trigger.Delay = "PT1M"
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" `
    -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger `
    -Settings $settings -Principal $principal -Force | Out-Null

Write-Host "Autostart ENABLED: '$TaskName' starts the stack 1 minute after logon."
Write-Host "Turn it off with: .\healthbuk-autostart.ps1 -Disable"
