@echo off
rem Payrolls: start the local development stack (after setup-local.bat). Close the windows to stop.
setlocal
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0deploy\windows\start-local.ps1"
echo.
pause
