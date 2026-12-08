# Registers the daily NAV capture with Windows Task Scheduler (current user).
#
#   powershell -ExecutionPolicy Bypass -File backend\scripts\register_capture_task.ps1
#   powershell -ExecutionPolicy Bypass -File backend\scripts\register_capture_task.ps1 -Remove
#
# When: every day at 09:00 (US closed at 04:00 Bangkok, SET not open yet) and
# at logon. A start missed because the PC was off runs as soon as it is on.
# Network: starts only with a network; low priority; 3 retries an hour apart
# when the run fails (exit 1 = no observed snapshot for today). The job itself
# makes requests only for missing data and honours the shared Yahoo cooldown.

param(
    [string]$TaskName = "BloombergTerminal NAV capture",
    [string]$Python = "",
    [string]$At = "09:00",
    [switch]$Remove
)

$ErrorActionPreference = "Stop"

if ($Remove) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Output "removed: $TaskName"
    exit 0
}

$backend = Split-Path -Parent $PSScriptRoot
if (-not $Python) { $Python = (Get-Command python -ErrorAction Stop).Source }
# pythonw would hide the console, but loses the log; the job writes its own
# output to backend\logs\capture_nav.log through cmd redirection.
$log = Join-Path $backend "logs\capture_nav.log"
New-Item -ItemType Directory -Force (Split-Path $log) | Out-Null
$cmd = "/c `"`"$Python`" -m scripts.capture_nav >> `"$log`" 2>&1`""

$action = New-ScheduledTaskAction -Execute "cmd.exe" -Argument $cmd -WorkingDirectory $backend
$triggers = @(
    (New-ScheduledTaskTrigger -Daily -At $At),
    (New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME")
)
$settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -RunOnlyIfNetworkAvailable `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -RestartCount 3 -RestartInterval (New-TimeSpan -Hours 1) `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 30) `
    -MultipleInstances IgnoreNew `
    -Priority 7

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $triggers -Settings $settings `
    -Description "Daily NAV snapshot + DB backup for the Bloomberg terminal (backend/scripts/capture_nav.py)" `
    -Force | Out-Null
Write-Output "registered: $TaskName  ($At daily + at logon; python: $Python)"
