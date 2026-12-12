[CmdletBinding()]
param(
    [string]$TaskName = "TradingOS-PreOpen-Market-Map",
    [string]$RunAt = "08:35"
)

$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$python = Join-Path $repoRoot ".venv\Scripts\python.exe"
$runner = Join-Path $repoRoot "tools\generate_preopen_market_maps.py"

if (-not (Test-Path $python)) {
    throw "Project virtual-environment Python not found: $python"
}
if (-not (Test-Path $runner)) {
    throw "Pre-open market-map runner not found: $runner"
}

$zone = Get-TimeZone
if ($zone.Id -ne "India Standard Time") {
    throw "Windows time zone must be India Standard Time for the 08:35 IST task. Current zone: $($zone.Id)"
}

$parts = $RunAt.Split(":")
if ($parts.Count -ne 2) {
    throw "RunAt must use 24-hour HH:mm format."
}
$hour = [int]$parts[0]
$minute = [int]$parts[1]
if ($hour -gt 9 -or ($hour -eq 9 -and $minute -ge 15) -or $hour -lt 0 -or $minute -lt 0 -or $minute -gt 59) {
    throw "Pre-open map task must be scheduled before 09:15 IST."
}

$action = New-ScheduledTaskAction -Execute $python -Argument ('"' + $runner + '"') -WorkingDirectory $repoRoot
$trigger = New-ScheduledTaskTrigger -Weekly -WeeksInterval 1 -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At ("{0:00}:{1:00}" -f $hour, $minute)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 20) -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$principal = New-ScheduledTaskPrincipal -UserId ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Description "Build immutable NIFTY, BANKNIFTY and SENSEX pre-open market maps using read-only Angel One historical candles. Broker order placement is disabled." -Force | Out-Null

Write-Host "Scheduled task installed: $TaskName" -ForegroundColor Green
Write-Host "Runs Monday-Friday at $RunAt IST while this Windows user is logged on."
Write-Host "If the PC starts after 09:15, the runner safely skips rather than creating a late map."
Write-Host "Local logs: $env:LOCALAPPDATA\TradingOS\logs"
