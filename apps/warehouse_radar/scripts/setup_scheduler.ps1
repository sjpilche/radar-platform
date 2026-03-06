# scripts/setup_scheduler.ps1
#
# Sets up Windows Task Scheduler tasks for Warehouse Tenant Radar:
#
#   1. RadarDailyRun     — runs "python main.py" every day at 6:00 AM
#   2. RadarWeeklyDigest — runs the email digest every Monday at 7:00 AM
#
# Requirements:
#   - Run this script as Administrator (right-click -> Run as Administrator)
#   - Python must be in PATH, or set $PythonExe below to the full path
#   - Set DIGEST_* env vars before running, or add them to the task below
#
# Usage:
#   Right-click PowerShell -> Run as Administrator, then:
#   cd C:\code\warehouse-tenant-radar
#   .\scripts\setup_scheduler.ps1
#
#   To remove tasks later:
#   Unregister-ScheduledTask -TaskName "RadarDailyRun" -Confirm:$false
#   Unregister-ScheduledTask -TaskName "RadarWeeklyDigest" -Confirm:$false

# ---------------------------------------------------------------------------
# Configuration — edit these to match your environment
# ---------------------------------------------------------------------------

$ProjectRoot = "C:\code\warehouse-tenant-radar"
$PythonExe   = "python"   # or full path like "C:\Python311\python.exe"

# Email digest settings (only needed for RadarWeeklyDigest task)
# These will be set as environment variables on the scheduled task.
# Leave empty strings to skip email sending (preview only).
$DigestSmtpUser     = ""   # e.g. "you@gmail.com"
$DigestSmtpPassword = ""   # Gmail app password
$DigestTo           = ""   # e.g. "broker@yourfirm.com"
$DigestSmtpHost     = "smtp.gmail.com"
$DigestSmtpPort     = "587"

# Daily run time
$DailyRunHour   = 6
$DailyRunMinute = 0

# Weekly digest time (runs on Monday)
$DigestHour   = 7
$DigestMinute = 0

# ---------------------------------------------------------------------------
# Task 1: Daily pipeline run
# ---------------------------------------------------------------------------

$DailyAction  = New-ScheduledTaskAction `
    -Execute $PythonExe `
    -Argument "main.py --full-run" `
    -WorkingDirectory $ProjectRoot

$DailyTrigger = New-ScheduledTaskTrigger `
    -Daily `
    -At ([datetime]::Today.AddHours($DailyRunHour).AddMinutes($DailyRunMinute))

$DailySettings = New-ScheduledTaskSettingsSet `
    -ExecutionTimeLimit (New-TimeSpan -Hours 2) `
    -RestartCount 1 `
    -RestartInterval (New-TimeSpan -Minutes 10) `
    -StartWhenAvailable `
    -RunOnlyIfNetworkAvailable

$DailyPrincipal = New-ScheduledTaskPrincipal `
    -UserId $env:USERNAME `
    -LogonType Interactive `
    -RunLevel Highest

Register-ScheduledTask `
    -TaskName "RadarDailyRun" `
    -Description "Warehouse Tenant Radar: daily data collection and scoring pipeline" `
    -Action $DailyAction `
    -Trigger $DailyTrigger `
    -Settings $DailySettings `
    -Principal $DailyPrincipal `
    -Force

Write-Host "RadarDailyRun task registered: runs daily at $DailyRunHour`:$('{0:D2}' -f $DailyRunMinute) AM"

# ---------------------------------------------------------------------------
# Task 2: Weekly email digest (Mondays)
# ---------------------------------------------------------------------------

$DigestAction = New-ScheduledTaskAction `
    -Execute $PythonExe `
    -Argument "scripts\weekly_digest.py" `
    -WorkingDirectory $ProjectRoot

$DigestTrigger = New-ScheduledTaskTrigger `
    -Weekly `
    -DaysOfWeek Monday `
    -At ([datetime]::Today.AddHours($DigestHour).AddMinutes($DigestMinute))

$DigestSettings = New-ScheduledTaskSettingsSet `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 10) `
    -StartWhenAvailable `
    -RunOnlyIfNetworkAvailable

# Build environment variables for the digest task
$EnvVars = @(
    "DIGEST_SMTP_HOST=$DigestSmtpHost",
    "DIGEST_SMTP_PORT=$DigestSmtpPort",
    "DIGEST_SMTP_USER=$DigestSmtpUser",
    "DIGEST_SMTP_PASSWORD=$DigestSmtpPassword",
    "DIGEST_TO=$DigestTo"
)

# Note: Task Scheduler doesn't support env vars natively via PS cmdlets,
# so we wrap the command in a small batch that sets them first.
$BatchPath = Join-Path $ProjectRoot "scripts\_run_digest.bat"
$BatchContent = @"
@echo off
SET DIGEST_SMTP_HOST=$DigestSmtpHost
SET DIGEST_SMTP_PORT=$DigestSmtpPort
SET DIGEST_SMTP_USER=$DigestSmtpUser
SET DIGEST_SMTP_PASSWORD=$DigestSmtpPassword
SET DIGEST_TO=$DigestTo
cd /d "$ProjectRoot"
$PythonExe scripts\weekly_digest.py
"@
Set-Content -Path $BatchPath -Value $BatchContent -Encoding ASCII

$DigestAction = New-ScheduledTaskAction `
    -Execute "cmd.exe" `
    -Argument "/c `"$BatchPath`"" `
    -WorkingDirectory $ProjectRoot

Register-ScheduledTask `
    -TaskName "RadarWeeklyDigest" `
    -Description "Warehouse Tenant Radar: weekly HTML email digest of top leads" `
    -Action $DigestAction `
    -Trigger $DigestTrigger `
    -Settings $DigestSettings `
    -Principal $DailyPrincipal `
    -Force

Write-Host "RadarWeeklyDigest task registered: runs every Monday at $DigestHour`:$('{0:D2}' -f $DigestMinute) AM"
Write-Host ""
Write-Host "Done. To verify, open Task Scheduler and look for 'RadarDailyRun' and 'RadarWeeklyDigest'."
Write-Host ""
Write-Host "To test immediately:"
Write-Host "  Start-ScheduledTask -TaskName 'RadarDailyRun'"
Write-Host "  Start-ScheduledTask -TaskName 'RadarWeeklyDigest'"
