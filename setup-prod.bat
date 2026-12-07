@echo off
rem Payrolls: production install on a Windows server (no Docker), HTTPS on your domain via Caddy.
rem Runs as Windows services that start at boot. Re-run after "git pull" to update.
rem Guide: docs\DEPLOY_WINDOWS.md
rem Options: -AppDomain payroll.yourcompany.in  -AcmeEmail it@yourcompany.in
rem          -DataDir C:\ProgramData\Payrolls  -SkipPdf  -SkipFirewall
setlocal
cd /d "%~dp0"

net session >nul 2>&1
if errorlevel 1 (
    echo Asking for administrator rights ^(needed to install services^)...
    if "%~1"=="" (powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs") else (powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -ArgumentList '%*' -Verb RunAs")
    exit /b
)

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0deploy\windows\setup-prod.ps1" %*
echo.
pause
