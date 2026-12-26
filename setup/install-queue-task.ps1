# Registers a Windows scheduled task that runs scripts/queue_run.py at fixed times while you are
# logged in; a run missed while the PC was off is made up for. No window opens (pythonw).
#
# Usage (PowerShell, from the repo folder):
#   .\setup\install-queue-task.ps1                      # install or update (10:00 and 18:00)
#   .\setup\install-queue-task.ps1 -At 09:00            # another time
#   .\setup\install-queue-task.ps1 -Remove              # uninstall
param([string[]]$At = @("10:00", "18:00"), [switch]$Remove)

$name = "n8n YouTube - Queue"
if ($Remove) {
    Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "Removed task '$name'."
    return
}

$repo = Split-Path $PSScriptRoot -Parent
$pyw = (Get-Command pythonw -ErrorAction SilentlyContinue).Source
if (-not $pyw) { throw "pythonw not found on PATH (it comes with the python.org installer)." }

$action = New-ScheduledTaskAction -Execute $pyw -Argument "`"$repo\scripts\queue_run.py`"" -WorkingDirectory $repo
$triggers = $At | ForEach-Object { New-ScheduledTaskTrigger -Daily -At $_ }
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 4) `
    -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $name -Action $action -Trigger $triggers -Settings $settings -Principal $principal `
    -Description "Schedules the videos waiting in the queue folder on YouTube and TikTok ($repo)" -Force -ErrorAction Stop | Out-Null
Write-Host "Installed task '$name': daily at $($At -join ', '). Log: $repo\logs\telegram_check.log   Remove: -Remove"
