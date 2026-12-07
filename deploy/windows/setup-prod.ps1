# Production install on a Windows server without Docker. Run via setup-prod.bat in the repo root.
# Guide: docs/DEPLOY_WINDOWS.md
#
# Installs what is missing (Git, uv + Python 3.12, Node.js LTS for the build, PostgreSQL 16,
# Memurai, Caddy, NSSM, MSYS2 Pango for PDFs), writes backend\.env with generated secrets,
# builds the app, migrates, and runs everything as Windows services that start at boot.
# Caddy gets HTTPS certificates for your domain from Let's Encrypt. Uploaded and generated
# files are kept in <DataDir>\files and downloaded through signed, expiring links (D-058).
#
# Re-run it after `git pull` to update: settings and data are kept, services are restarted.

param(
    [string]$AppDomain = '',
    [string]$AcmeEmail = '',
    [string]$DataDir = 'C:\ProgramData\Payrolls',
    [switch]$SkipPdf,        # do not install MSYS2/Pango; payslips are stored as HTML instead of PDF
    [switch]$SkipFirewall    # do not add Windows Firewall rules for ports 80/443
)

. (Join-Path $PSScriptRoot 'common.ps1')
Assert-Admin

Write-Host 'Payrolls - production setup (Windows, no Docker)' -ForegroundColor Green
Write-Note "repository: $RepoRoot"
Write-Note "data:       $DataDir"

if ($RepoRoot.Contains(' ') -or $DataDir.Contains(' ')) {
    Stop-Setup "Use folders without spaces, e.g. clone to C:\Payrolls (now: $RepoRoot, data: $DataDir)."
}
Assert-Winget

$BinDir = Join-Path $DataDir 'bin'
$LogDir = Join-Path $DataDir 'logs'
$SecretsDir = Join-Path $DataDir 'secrets'
$ConfigDir = Join-Path $DataDir 'config'
$FilesDir = Join-Path $DataDir 'files'
New-Item -ItemType Directory -Force -Path $DataDir, $BinDir, $LogDir, $SecretsDir, $ConfigDir, $FilesDir,
    (Join-Path $DataDir 'backups') | Out-Null
Protect-Folder $DataDir   # payslips, backups and keys: Administrators and SYSTEM only

$Services = @{
    Api       = 'Payrolls-API'
    Worker    = 'Payrolls-Worker'
    Scheduler = 'Payrolls-Scheduler'
    Caddy     = 'Payrolls-Caddy'
}
$EnvHeader = @(
    '# Production settings, written by setup-prod.bat (docs/DEPLOY_WINDOWS.md).',
    '# KEEP A COPY OFFLINE: without FIELD_ENCRYPTION_KEYS and BLIND_INDEX_KEY the PAN, Aadhaar,',
    '# bank and UAN data cannot be read, even from a backup. Edit, then run setup-prod.bat again.')

# ------------------------------------------------------------------ 1. settings
Write-Step '1/8 Settings (backend\.env)'
$envPath = Join-Path $BackendDir '.env'
$cfg = Read-EnvFile $envPath

if (-not $cfg.Contains('APP_DOMAIN')) {
    Write-Host '    Answer a few questions. Everything is saved in backend\.env (you can edit it later'
    Write-Host '    and run setup-prod.bat again to apply changes).'
    if (-not $AppDomain) { $AppDomain = Read-Value '    Web address of the app (DNS must point to this server), e.g. payroll.yourcompany.in' }
    if (-not $AppDomain) { Stop-Setup 'The app needs a domain name.' }
    $AppDomain = $AppDomain.Trim().ToLower() -replace '^https?://', '' -replace '/.*$', ''
    if (-not $AcmeEmail) { $AcmeEmail = Read-Value "    Email for Let's Encrypt certificate notices" "it@$($AppDomain -replace '^[^.]+\.', '')" }
    Write-Host '    Outgoing email (password resets, payslips, approvals). Leave the server empty to set it up later.'
    $smtpHost = Read-Value '    SMTP server, e.g. smtp.gmail.com / smtp.office365.com / smtp.zoho.in'
    $smtpPort = '587'; $smtpUser = ''; $smtpPassword = ''; $fromEmail = "Payroll <payroll@$AppDomain>"
    if ($smtpHost) {
        $smtpPort = Read-Value '    SMTP port' '587'
        $smtpUser = Read-Value '    SMTP user name'
        $smtpPassword = Read-Secret '    SMTP password'
        $fromEmail = Read-Value '    Sender shown on emails' "Payroll <$smtpUser>"
    } else {
        $smtpHost = 'localhost'
    }
    $cfg = [ordered]@{
        APP_DOMAIN            = $AppDomain
        ACME_EMAIL            = $AcmeEmail
        DJANGO_SECRET_KEY     = New-HexSecret 32
        POSTGRES_PASSWORD     = New-HexSecret 24
        FIELD_ENCRYPTION_KEYS = New-FernetKey
        BLIND_INDEX_KEY       = New-HexSecret 32
        EMAIL_HOST            = $smtpHost
        EMAIL_PORT            = $smtpPort
        EMAIL_HOST_USER       = $smtpUser
        EMAIL_HOST_PASSWORD   = $smtpPassword
        EMAIL_USE_TLS         = 'true'
        DEFAULT_FROM_EMAIL    = $fromEmail
        SIGNUP_ENABLED        = 'false'
        S3_SIGNED_URL_TTL     = '300'
        LOG_LEVEL             = 'INFO'
        PDF_BACKEND           = 'weasyprint'
        FILE_STORAGE_ROOT     = $FilesDir
    }
} else {
    Write-Note "using existing settings for $($cfg['APP_DOMAIN'])"
}

# Derived values: always recomputed, so editing APP_DOMAIN or POSTGRES_PASSWORD is enough.
$app = $cfg['APP_DOMAIN']
$cfg['DJANGO_ALLOWED_HOSTS'] = $app
$cfg['CSRF_TRUSTED_ORIGINS'] = "https://$app"
$cfg['CORS_ALLOWED_ORIGINS'] = "https://$app"
$cfg['FRONTEND_URL'] = "https://$app"
$cfg['DATABASE_URL'] = "postgres://payrolls:$($cfg['POSTGRES_PASSWORD'])@127.0.0.1:5432/payrolls"
$cfg['REDIS_URL'] = 'redis://127.0.0.1:6379/0'
$cfg['FILE_STORAGE'] = 'local'
if (-not $cfg['FILE_STORAGE_ROOT']) { $cfg['FILE_STORAGE_ROOT'] = $FilesDir }
$cfg['TRUST_X_FORWARDED_FOR'] = 'true'   # Caddy replaces any client-sent X-Forwarded-For

Write-EnvFile $envPath $cfg $EnvHeader
Protect-File $envPath
Write-Note 'backend\.env written (readable by Administrators and SYSTEM only)'

# ------------------------------------------------------------------ 2. tools
Write-Step '2/8 Tools (Git, uv, Python 3.12, Node.js, NSSM, Caddy, PDF libraries)'
Install-IfMissing 'git' 'Git.Git' 'Git'
Install-IfMissing 'uv' 'astral-sh.uv' 'uv'
Install-IfMissing 'node' 'OpenJS.NodeJS.LTS' 'Node.js LTS (used to build the screens)'
Install-IfMissing 'nssm' 'NSSM.NSSM' 'NSSM (runs the app as Windows services)' -MachineScope
# Services must not depend on files in an administrator's profile: keep our own copies.
$nssm = Join-Path $BinDir 'nssm.exe'
if (-not (Test-Path $nssm)) { Copy-Item (Get-ExecutablePath 'nssm') $nssm }
$caddy = Join-Path $BinDir 'caddy.exe'
if (-not (Test-Path $caddy)) {
    Save-Download 'https://caddyserver.com/api/download?os=windows&arch=amd64' $caddy
} else {
    Write-Note 'Caddy already downloaded (delete bin\caddy.exe and re-run to update it)'
}
# Python lives under ProgramData so the services (running as SYSTEM) never use a user profile.
$env:UV_PYTHON_INSTALL_DIR = Join-Path $DataDir 'python'
$env:UV_PYTHON_PREFERENCE = 'only-managed'
Invoke-Checked 'Installing Python 3.12' { & uv python install 3.12 }

$pdfDlls = 'C:\msys64\mingw64\bin'
if (-not $SkipPdf) {
    Write-Note 'PDF support: MSYS2 + Pango (used by WeasyPrint)'
    $msysBash = 'C:\msys64\usr\bin\bash.exe'
    if (-not (Test-Path $msysBash)) { Install-WingetPackage -Id 'MSYS2.MSYS2' -Name 'MSYS2' }
    if (Test-Path $msysBash) {
        & $msysBash -lc 'pacman -S --noconfirm --needed mingw-w64-x86_64-pango' | Out-Host
    } else {
        Write-Warn 'MSYS2 did not install to C:\msys64; payslips will be stored as HTML.'
    }
}

# ------------------------------------------------------------------ 3. database and redis
Write-Step '3/8 PostgreSQL 16 and Redis (Memurai)'
$pgAdmin = Resolve-PostgresAdmin (Join-Path $SecretsDir 'postgres-admin-password.txt')
$pgBin = Find-PostgresBin
if (-not $pgBin) { Stop-Setup 'psql.exe not found. Is PostgreSQL installed in C:\Program Files\PostgreSQL?' }
Initialize-AppDatabase -Bin $pgBin -SuperUser $pgAdmin.User -SuperPassword $pgAdmin.Password `
    -Role 'payrolls' -RolePassword $cfg['POSTGRES_PASSWORD'] -Database 'payrolls'
Install-Redis
$dependsOn = @()
$pgService = Get-Service 'postgresql*' -ErrorAction SilentlyContinue | Select-Object -First 1
if ($pgService) { $dependsOn += $pgService.Name }
$redisService = Get-Service 'Memurai*', 'Redis*' -ErrorAction SilentlyContinue | Select-Object -First 1
if ($redisService) { $dependsOn += $redisService.Name }

# ------------------------------------------------------------------ 4. backend
Write-Step '4/8 Backend packages, database tables, static files'
foreach ($name in $Services.Api, $Services.Worker, $Services.Scheduler) {
    if (Get-Service $name -ErrorAction SilentlyContinue) { Stop-Service $name -Force; Write-Note "stopped $name for the update" }
}
$python = Join-Path $BackendDir '.venv\Scripts\python.exe'
$env:DJANGO_SETTINGS_MODULE = 'config.settings.prod'
Push-Location $BackendDir
try {
    Invoke-Checked 'uv sync' { & uv sync --frozen --no-dev }
    $cfg['PDF_BACKEND'] = 'html'
    if (-not $SkipPdf) {
        $env:WEASYPRINT_DLL_DIRECTORIES = $pdfDlls
        Get-NativeOutput { & $python -c "import weasyprint; weasyprint.HTML(string='<p>ok</p>').write_pdf()" } | Out-Null
        if ($LASTEXITCODE -eq 0) {
            Write-Note 'PDF generation works'
            $cfg['PDF_BACKEND'] = 'weasyprint'
        } else {
            Write-Warn 'PDF generation does not work yet; payslips and letters will be stored as HTML.'
        }
    }
    Write-EnvFile $envPath $cfg $EnvHeader
    Invoke-Checked 'Database migrations' { & $python manage.py migrate --noinput }
    Invoke-Checked 'collectstatic' { & $python manage.py collectstatic --noinput }
} finally {
    Pop-Location
}

# ------------------------------------------------------------------ 5. frontend
Write-Step '5/8 Building the screens (frontend\dist)'
Push-Location $FrontendDir
try {
    Invoke-Checked 'npm ci' { & npm ci --no-audit --no-fund }
    Invoke-Checked 'npm run build' { & npm run build }
} finally {
    Pop-Location
}

# ------------------------------------------------------------------ 6. services
Write-Step '6/8 Windows services'

function Set-PayrollsService {
    param([string]$Name, [string]$Description, [string]$Exe, [string]$Arguments,
        [string]$Directory, [string[]]$Environment = @(), [string[]]$DependsOn = @())
    if (-not (Get-Service $Name -ErrorAction SilentlyContinue)) {
        & $nssm install $Name $Exe | Out-Null
    }
    & $nssm set $Name Application $Exe | Out-Null
    & $nssm set $Name AppParameters $Arguments | Out-Null
    & $nssm set $Name AppDirectory $Directory | Out-Null
    & $nssm set $Name DisplayName $Name | Out-Null
    & $nssm set $Name Description $Description | Out-Null
    & $nssm set $Name Start SERVICE_AUTO_START | Out-Null
    & $nssm set $Name AppStdout (Join-Path $LogDir "$Name.log") | Out-Null
    & $nssm set $Name AppStderr (Join-Path $LogDir "$Name.log") | Out-Null
    & $nssm set $Name AppRotateFiles 1 | Out-Null
    & $nssm set $Name AppRotateOnline 1 | Out-Null
    & $nssm set $Name AppRotateBytes 10485760 | Out-Null
    & $nssm set $Name AppStopMethodConsole 15000 | Out-Null   # let workers finish the current task
    & $nssm set $Name AppRestartDelay 5000 | Out-Null
    if ($Environment.Count -gt 0) { & $nssm set $Name AppEnvironmentExtra @Environment | Out-Null }
    if ($DependsOn.Count -gt 0) { & $nssm set $Name DependOnService @DependsOn | Out-Null }
    Write-Note "configured $Name"
}

$djangoEnv = @('DJANGO_SETTINGS_MODULE=config.settings.prod', "WEASYPRINT_DLL_DIRECTORIES=$pdfDlls")
Set-PayrollsService -Name $Services.Api -Description 'Payrolls API (waitress, 127.0.0.1:8000)' `
    -Exe $python -Arguments '-m config.waitress_serve' -Directory $BackendDir `
    -Environment $djangoEnv -DependsOn $dependsOn
# Windows has no fork(): the worker uses threads instead of processes
Set-PayrollsService -Name $Services.Worker -Description 'Payrolls background jobs (Celery worker)' `
    -Exe $python -Arguments '-m celery -A config worker -l info -P threads -c 4 -Q default,payroll,reports,mail' `
    -Directory $BackendDir -Environment $djangoEnv -DependsOn $dependsOn
Set-PayrollsService -Name $Services.Scheduler -Description 'Payrolls scheduled jobs (Celery beat)' `
    -Exe $python -Arguments '-m celery -A config beat -l info' -Directory $BackendDir `
    -Environment $djangoEnv -DependsOn $dependsOn

$caddyfile = Join-Path $ConfigDir 'Caddyfile'
Copy-Item -Force (Join-Path $PSScriptRoot 'Caddyfile') $caddyfile
$caddyEnv = @("APP_DOMAIN=$app", "ACME_EMAIL=$($cfg['ACME_EMAIL'])",
    "PAYROLLS_ROOT=$($RepoRoot.Replace('\', '/'))", "PAYROLLS_DATA=$($DataDir.Replace('\', '/'))",
    "XDG_DATA_HOME=$(Join-Path $DataDir 'caddy')", "XDG_CONFIG_HOME=$(Join-Path $DataDir 'caddy-config')")
Set-PayrollsService -Name $Services.Caddy -Description 'Payrolls HTTPS front door (Caddy, ports 80/443)' `
    -Exe $caddy -Arguments "run --config $caddyfile --adapter caddyfile" -Directory $DataDir `
    -Environment $caddyEnv

# validate with the same variables the service gets
foreach ($pair in $caddyEnv) {
    $k, $v = $pair -split '=', 2
    Set-Item -Path "Env:$k" -Value $v
}
Get-NativeOutput { & $caddy validate --config $caddyfile --adapter caddyfile } | Out-Null
if ($LASTEXITCODE -ne 0) {
    & $caddy validate --config $caddyfile --adapter caddyfile
    Stop-Setup 'The Caddyfile is not valid (see above).'
}

# ------------------------------------------------------------------ 7. start
Write-Step '7/8 Starting services and opening the firewall'
foreach ($name in $Services.Api, $Services.Worker, $Services.Scheduler) { Start-Service $name }
if (-not (Wait-Port 8000 60)) { Stop-Setup "The API did not start. See $LogDir\$($Services.Api).log" }

if ((Get-Service $Services.Caddy).Status -eq 'Running') {
    Restart-Service $Services.Caddy
} else {
    foreach ($port in 80, 443) {
        if (Test-Port $port) {
            Write-Warn "Port $port is already used by another program (IIS?). Stop it, or Caddy cannot start."
        }
    }
    Start-Service $Services.Caddy
}

if (-not $SkipFirewall) {
    if (-not (Get-NetFirewallRule -DisplayName 'Payrolls HTTPS (TCP)' -ErrorAction SilentlyContinue)) {
        New-NetFirewallRule -DisplayName 'Payrolls HTTPS (TCP)' -Direction Inbound -Protocol TCP -LocalPort 80, 443 -Action Allow | Out-Null
        New-NetFirewallRule -DisplayName 'Payrolls HTTPS (UDP)' -Direction Inbound -Protocol UDP -LocalPort 443 -Action Allow | Out-Null
        Write-Note 'firewall: ports 80 and 443 opened'
    }
}

# ------------------------------------------------------------------ 8. backups and first company
Write-Step '8/8 Nightly backup and your company'
$backupScript = Join-Path $PSScriptRoot 'backup.ps1'
$action = New-ScheduledTaskAction -Execute 'powershell.exe' `
    -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$backupScript`" -DataDir `"$DataDir`""
$trigger = New-ScheduledTaskTrigger -Daily -At '01:30'
$principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
Register-ScheduledTask -TaskName 'Payrolls backup' -Action $action -Trigger $trigger -Principal $principal `
    -Description "Database dump and files to $DataDir\backups (kept 30 days)" -Force | Out-Null
Write-Note "scheduled task 'Payrolls backup' runs daily at 01:30 -> $DataDir\backups"

Push-Location $BackendDir
try {
    $orgs = Get-NativeOutput { & $python manage.py shell -c 'from apps.core.models import Tenant; print(Tenant.objects.count())' }
    if ((($orgs -split "`n") | Select-Object -Last 1).Trim() -eq '0') {
        Write-Host ''
        if (Read-YesNo '    No organisation yet. Create your company and its admin login now?' $true) {
            $company = Read-Value '    Company legal name, e.g. Your Company Private Limited'
            $adminEmail = Read-Value '    Admin email (your sign-in)'
            $adminName = Read-Value '    Admin full name'
            if ($company -and $adminEmail -and $adminName) {
                & $python manage.py create_organisation --company $company --admin-email $adminEmail --admin-name $adminName
            } else {
                Write-Warn 'skipped (missing answers). See docs/DEPLOY_WINDOWS.md, "Create your company".'
            }
        }
    }
} finally {
    Pop-Location
}

# ------------------------------------------------------------------ done
$health = Get-NativeOutput { & curl.exe -s -o NUL -w '%{http_code}' -H "Host: $app" -H 'X-Forwarded-Proto: https' http://127.0.0.1:8000/api/v1/health/ }
$public = Get-NativeOutput { & curl.exe -s -o NUL -w '%{http_code}' --max-time 20 "https://$app/api/v1/health/" }
Write-Host ''
Write-Host 'Setup complete.' -ForegroundColor Green
Write-Host "  API on this machine: HTTP $health"
if ($public -eq '200') {
    Write-Host "  https://$app is live." -ForegroundColor Green
} else {
    Write-Host "  https://$app is not reachable yet (HTTP $public). Check that DNS for $app points to this"
    Write-Host '  server and that ports 80/443 are forwarded to it; Caddy keeps retrying the certificate.'
    Write-Host "  Caddy log: $LogDir\$($Services.Caddy).log"
}
Write-Host ''
Write-Host '  BACK UP backend\.env NOW (password manager or encrypted USB drive). It holds the keys' -ForegroundColor Yellow
Write-Host '  that encrypt PAN, Aadhaar and bank numbers; without it backups cannot be read.' -ForegroundColor Yellow
Write-Host "  Copy $DataDir\backups to another machine regularly."
Write-Host '  To update later: git pull, then run setup-prod.bat again.'
