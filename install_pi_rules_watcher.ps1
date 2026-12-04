param(
    [string]$Python = "",
    [string]$Project = $PSScriptRoot
)

$ErrorActionPreference = "Stop"
$TaskName = "Pi Personal Rules Daily Check"
$LegacyTaskName = "Pi Personal Rules Watcher"
$ReminderTaskName = "Pi Rules Daily Reminder"
$Script = Join-Path $Project "sync_pi_rules.py"
if (-not (Test-Path -LiteralPath $Script)) {
    throw "Cannot find sync_pi_rules.py at $Script"
}

$PythonExe = if ([string]::IsNullOrWhiteSpace($Python)) { (Get-Command python).Source } else { $Python }
$WindowlessPython = Join-Path (Split-Path -Parent $PythonExe) "pythonw.exe"
if (Test-Path -LiteralPath $WindowlessPython) { $PythonExe = $WindowlessPython }
$Action = New-ScheduledTaskAction `
    -Execute $PythonExe `
    -Argument "`"$Script`" daily-check" `
    -WorkingDirectory $Project
$Triggers = @(
    (New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME),
    (New-ScheduledTaskTrigger -Daily -At "9:00AM")
)
$Settings = New-ScheduledTaskSettingsSet `
    -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -MultipleInstances IgnoreNew `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable

$Legacy = Get-ScheduledTask -TaskName $LegacyTaskName -ErrorAction SilentlyContinue
$Old = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($Legacy) { Stop-ScheduledTask -TaskName $LegacyTaskName -ErrorAction SilentlyContinue }
if ($Old) { Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue }
Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $Action `
    -Trigger $Triggers `
    -Settings $Settings `
    -Description "Runs one scheduled Pi rules check and daily incremental analysis; no continuous polling." `
    -Force | Out-Null

if ($Legacy) { Unregister-ScheduledTask -TaskName $LegacyTaskName -Confirm:$false }
$OldReminder = Get-ScheduledTask -TaskName $ReminderTaskName -ErrorAction SilentlyContinue
if ($OldReminder) { Unregister-ScheduledTask -TaskName $ReminderTaskName -Confirm:$false }

Start-ScheduledTask -TaskName $TaskName
Write-Output "Installed and started one-shot scheduled task: $TaskName"
Write-Output "Removed legacy watcher task: $([bool]$Legacy)"
