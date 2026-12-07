@echo off
rem Payrolls: install everything for local development on Windows (no Docker) and start it.
rem Double-click, or run from a prompt. Options: -Demo  -NoDemo  -NoStart
rem Details: README.md, "Windows without Docker".
setlocal
cd /d "%~dp0"

net session >nul 2>&1
if errorlevel 1 (
    echo Asking for administrator rights ^(needed to install PostgreSQL and Memurai^)...
    if "%~1"=="" (powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs") else (powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -ArgumentList '%*' -Verb RunAs")
    exit /b
)

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0deploy\windows\setup-local.ps1" %*
echo.
pause
