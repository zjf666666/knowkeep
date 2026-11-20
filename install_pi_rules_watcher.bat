@echo off
setlocal
set "SCRIPT_DIR=%~dp0"
set "PS1=%SCRIPT_DIR%install_pi_rules_watcher.ps1"

if not exist "%PS1%" (
  echo ERROR: Cannot find "%PS1%"
  exit /b 1
)

powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%PS1%" -Project "%SCRIPT_DIR%."
if errorlevel 1 (
  echo ERROR: Failed to install or start the Pi rules watcher task.
  exit /b 1
)
echo Pi rules daily check is installed. It runs at logon and daily at 9:00, then exits.
endlocal
