# Starts the local development stack, each part in its own window (close a window to stop it).
# Run via start-local.bat in the repo root, after setup-local.bat.

. (Join-Path $PSScriptRoot 'common.ps1')
Update-SessionPath

$LocalDir = Join-Path $RepoRoot '.local'
if (-not (Test-Path (Join-Path $BackendDir '.env')) -or -not (Test-Path (Join-Path $FrontendDir 'node_modules'))) {
    Stop-Setup 'Run setup-local.bat first.'
}
New-Item -ItemType Directory -Force -Path $LocalDir | Out-Null

function Start-Window([string]$Title, [string]$Directory, [string]$Command, [switch]$Minimized) {
    if (Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowTitle -eq "Payrolls - $Title" }) {
        Write-Note "$Title is already running"
        return
    }
    $script = "`$host.UI.RawUI.WindowTitle = 'Payrolls - $Title'; Set-Location '$Directory'; $Command"
    $style = 'Normal'
    if ($Minimized) { $style = 'Minimized' }
    Start-Process -FilePath 'powershell.exe' -WindowStyle $style `
        -ArgumentList @('-NoExit', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-Command', $script) | Out-Null
    Write-Note "started $Title"
}

Write-Step 'Starting Payrolls (development)'

# PostgreSQL and Memurai run as Windows services; start them if they are stopped.
foreach ($pattern in 'postgresql*', 'Memurai*', 'Redis*') {
    Get-Service $pattern -ErrorAction SilentlyContinue | Where-Object Status -ne 'Running' | ForEach-Object {
        try { Start-Service $_.Name; Write-Note "started service $($_.Name)" }
        catch { Write-Warn "could not start $($_.Name); run this as administrator or start it in services.msc" }
    }
}
if (-not (Wait-Port 5432 30)) { Write-Warn 'PostgreSQL is not answering on port 5432.' }
if (-not (Wait-Port 6379 15)) { Write-Warn 'Redis/Memurai is not answering on port 6379.' }

if (-not (Test-Port 1025)) {
    Start-Window 'Mailpit' $LocalDir 'mailpit --smtp 127.0.0.1:1025 --listen 127.0.0.1:8025' -Minimized
}
if (-not (Test-Port 8000)) {
    Start-Window 'API' $BackendDir 'uv run --frozen python manage.py runserver 127.0.0.1:8000'
}
# Windows has no fork(): the worker runs tasks one at a time in a single process (-P solo)
Start-Window 'Worker' $BackendDir 'uv run --frozen celery -A config worker -l info -P solo -Q default,payroll,reports,mail' -Minimized
Start-Window 'Scheduler' $BackendDir 'uv run --frozen celery -A config beat -l info' -Minimized
if (-not (Test-Port 5173)) {
    Start-Window 'Web' $FrontendDir 'npm run dev'
}

if (Wait-Port 5173 90) {
    Start-Process 'http://localhost:5173'
    Write-Host ''
    Write-Host 'Running at http://localhost:5173  (emails: http://localhost:8025)' -ForegroundColor Green
} else {
    Write-Warn 'The web app did not start within 90 seconds; check the "Payrolls - Web" window.'
}
