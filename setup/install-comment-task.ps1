# Registers a Windows scheduled task that runs scripts/comment_run.py shortly after the publish times
# while you are logged in; a run missed while the PC was off is made up for. No window opens (pythonw).
#
# Usage (PowerShell, from the repo folder):
#   .\setup\install-comment-task.ps1                      # install or update (20:10, and 10:20 to catch up)
#   .\setup\install-comment-task.ps1 -At 17:10,20:10      # other times
#   .\setup\install-comment-task.ps1 -Remove              # uninstall
param([string[]]$At = @("10:20", "20:10"), [switch]$Remove)

$name = "n8n YouTube - Comments"
if ($Remove) {
    Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "Removed task '$name'."
    return
}

$repo = Split-Path $PSScriptRoot -Parent
$pyw = (Get-Command pythonw -ErrorAction SilentlyContinue).Source
if (-not $pyw) { throw "pythonw not found on PATH (it comes with the python.org installer)." }

$action = New-ScheduledTaskAction -Execute $pyw -Argument "`"$repo\scripts\comment_run.py`"" -WorkingDirectory $repo
$triggers = $At | ForEach-Object { New-ScheduledTaskTrigger -Daily -At $_ }
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 1) `
    -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $name -Action $action -Trigger $triggers -Settings $settings -Principal $principal `
    -Description "Writes the comment to pin under queue videos that went public ($repo)" -Force -ErrorAction Stop | Out-Null
Write-Host "Installed task '$name': daily at $($At -join ', '). Log: $repo\logs\telegram_check.log   Remove: -Remove"
