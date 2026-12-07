# Developer setup on Windows without Docker. Run via setup-local.bat in the repo root.
# Installs what is missing (Git, uv + Python 3.12, Node.js LTS, PostgreSQL 16, Memurai,
# Mailpit), creates the database and backend\.env, installs the app's packages, migrates,
# optionally loads demo data, then starts everything (start-local.bat).
# Uploaded and generated files are kept in backend\media (FILE_STORAGE=local, D-058).
# Safe to run again: existing installs, data and settings are kept.

param(
    [switch]$Demo,        # load demo data without asking
    [switch]$NoDemo,      # skip demo data without asking
    [switch]$NoStart      # do not start the app at the end
)

. (Join-Path $PSScriptRoot 'common.ps1')
Assert-Admin
Assert-Winget

$LocalDir = Join-Path $RepoRoot '.local'          # git-ignored: settings for this PC
New-Item -ItemType Directory -Force -Path $LocalDir | Out-Null

Write-Host 'Payrolls - local development setup' -ForegroundColor Green
Write-Note "repository: $RepoRoot"

# ------------------------------------------------------------------ 1. tools
Write-Step '1/6 Tools (Git, uv, Python 3.12, Node.js, Mailpit)'
Install-IfMissing 'git' 'Git.Git' 'Git'
Install-IfMissing 'uv' 'astral-sh.uv' 'uv'
Install-IfMissing 'node' 'OpenJS.NodeJS.LTS' 'Node.js LTS'
Install-IfMissing 'mailpit' 'axllent.mailpit' 'Mailpit (catches outgoing email)'
Invoke-Checked 'Installing Python 3.12' { & uv python install 3.12 }

# ------------------------------------------------------------------ 2. services
Write-Step '2/6 PostgreSQL 16 and Redis (Memurai)'
$pgAdmin = Resolve-PostgresAdmin (Join-Path $LocalDir 'postgres-admin-password.txt')
$pgBin = Find-PostgresBin
if (-not $pgBin) { Stop-Setup 'psql.exe not found. Is PostgreSQL installed in C:\Program Files\PostgreSQL?' }
Initialize-AppDatabase -Bin $pgBin -SuperUser $pgAdmin.User -SuperPassword $pgAdmin.Password `
    -Role 'payrolls' -RolePassword 'payrolls' -Database 'payrolls' -CreateDb
Install-Redis

# ------------------------------------------------------------------ 3. settings
Write-Step '3/6 Settings (backend\.env)'
$envPath = Join-Path $BackendDir '.env'
$existing = Read-EnvFile $envPath
$defaults = [ordered]@{
    DJANGO_SECRET_KEY     = New-HexSecret 32
    DJANGO_DEBUG          = 'true'
    DJANGO_ALLOWED_HOSTS  = 'localhost,127.0.0.1'
    DATABASE_URL          = 'postgres://payrolls:payrolls@localhost:5432/payrolls'
    REDIS_URL             = 'redis://localhost:6379/0'
    FILE_STORAGE          = 'local'
    EMAIL_HOST            = 'localhost'
    EMAIL_PORT            = '1025'
    CORS_ALLOWED_ORIGINS  = 'http://localhost:5173'
    CSRF_TRUSTED_ORIGINS  = 'http://localhost:5173'
    FRONTEND_URL          = 'http://localhost:5173'
    FIELD_ENCRYPTION_KEYS = New-FernetKey
    BLIND_INDEX_KEY       = New-HexSecret 32
    SIGNUP_ENABLED        = 'true'
}
if ($existing.Count -eq 0) {
    Write-EnvFile $envPath $defaults @('# Local development settings, written by setup-local.bat. Not for production.')
    Write-Note 'created backend\.env'
} else {
    # keep every existing value (changing the keys would make encrypted data unreadable)
    $added = @()
    foreach ($key in $defaults.Keys) {
        if (-not $existing.Contains($key)) { $existing[$key] = $defaults[$key]; $added += $key }
    }
    if ($added.Count -gt 0) {
        Add-Content -Path $envPath -Encoding ascii -Value ($added | ForEach-Object { "$_=$($existing[$_])" })
        Write-Note "backend\.env kept; added $($added -join ', ')"
    } else {
        Write-Note 'backend\.env kept as it is'
    }
}

# ------------------------------------------------------------------ 4. backend
Write-Step '4/6 Backend packages and database tables'
Push-Location $BackendDir
try {
    Invoke-Checked 'uv sync' { & uv sync --frozen }
    Invoke-Checked 'Database migrations' { & uv run --frozen python manage.py migrate --noinput }
} finally {
    Pop-Location
}

# ------------------------------------------------------------------ 5. frontend
Write-Step '5/6 Frontend packages'
Push-Location $FrontendDir
try { Invoke-Checked 'npm ci' { & npm ci --no-audit --no-fund } } finally { Pop-Location }

# ------------------------------------------------------------------ 6. data
Write-Step '6/6 Demo data'
$loadDemo = $Demo
if (-not $Demo -and -not $NoDemo) {
    $loadDemo = Read-YesNo '    Load the demo organisation (sample employees and a login for every role)?' $true
}
if ($loadDemo) {
    Push-Location $BackendDir
    try { Invoke-Checked 'seed_demo' { & uv run --frozen python manage.py seed_demo } } finally { Pop-Location }
} else {
    Write-Note 'skipped. Create your own organisation from the sign-in page ("Create your organisation").'
}

Write-Host ''
Write-Host 'Setup complete.' -ForegroundColor Green
Write-Host '  Start the app any time with start-local.bat (repo root).'
Write-Host '  App        http://localhost:5173'
Write-Host '  API docs   http://localhost:8000/api/v1/docs/'
Write-Host '  Email      http://localhost:8025 (Mailpit: sign-up and password links land here)'
Write-Host '  Tests      cd backend; uv run pytest      cd frontend; npm test'

if (-not $NoStart) {
    & (Join-Path $PSScriptRoot 'start-local.ps1')
}
