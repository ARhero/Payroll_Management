# Helpers shared by setup-local.ps1 and setup-prod.ps1 (Windows, no Docker).
# Windows PowerShell 5.1 compatible. Keep this file ASCII-only: 5.1 reads BOM-less files as ANSI.

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'   # Invoke-WebRequest is very slow with the progress bar
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$BackendDir = Join-Path $RepoRoot 'backend'
$FrontendDir = Join-Path $RepoRoot 'frontend'

function Write-Step([string]$Text) {
    Write-Host ''
    Write-Host "==> $Text" -ForegroundColor Cyan
}

function Write-Note([string]$Text) { Write-Host "    $Text" -ForegroundColor DarkGray }
function Write-Warn([string]$Text) { Write-Host "    WARNING: $Text" -ForegroundColor Yellow }

function Stop-Setup([string]$Text) {
    Write-Host ''
    Write-Host "SETUP STOPPED: $Text" -ForegroundColor Red
    exit 1
}

function Assert-Admin {
    $principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        Stop-Setup 'Run this from an administrator prompt (the .bat file asks for this itself).'
    }
}

function Update-SessionPath {
    # Pick up PATH changes made by installers without opening a new window.
    $machine = [Environment]::GetEnvironmentVariable('Path', 'Machine')
    $user = [Environment]::GetEnvironmentVariable('Path', 'User')
    $links = Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Links'
    $env:Path = "$machine;$user;$links;C:\Program Files\WinGet\Links"
}

function Test-Command([string]$Name) {
    return [bool](Get-Command $Name -ErrorAction SilentlyContinue)
}

function Test-Port([int]$Port, [string]$HostName = '127.0.0.1') {
    $client = New-Object Net.Sockets.TcpClient
    try {
        $wait = $client.BeginConnect($HostName, $Port, $null, $null)
        if (-not $wait.AsyncWaitHandle.WaitOne(700)) { return $false }
        $client.EndConnect($wait)
        return $true
    } catch {
        return $false
    } finally {
        $client.Close()
    }
}

function Wait-Port([int]$Port, [int]$Seconds = 60) {
    for ($i = 0; $i -lt $Seconds; $i++) {
        if (Test-Port $Port) { return $true }
        Start-Sleep -Seconds 1
    }
    return $false
}

function Assert-Winget {
    Update-SessionPath
    if (-not (Test-Command 'winget')) {
        Stop-Setup ('winget (Windows Package Manager) was not found. Install "App Installer" from the ' +
            'Microsoft Store, or on Windows Server see https://learn.microsoft.com/windows/package-manager/winget/ ' +
            'then run this again.')
    }
}

function Install-WingetPackage {
    param(
        [Parameter(Mandatory)] [string]$Id,
        [string]$Name = $Id,
        [string]$Override = '',
        [switch]$MachineScope
    )
    Write-Note "installing $Name (winget $Id) ..."
    $wingetArgs = @('install', '--id', $Id, '--exact', '--silent', '--disable-interactivity',
        '--accept-package-agreements', '--accept-source-agreements')
    if ($MachineScope) { $wingetArgs += @('--scope', 'machine') }
    if ($Override) { $wingetArgs += @('--override', $Override) }
    & winget @wingetArgs | Out-Host
    # 0 = installed; -1978335189 (0x8A15002B) = already installed / no newer version
    if ($LASTEXITCODE -ne 0 -and $LASTEXITCODE -ne -1978335189) {
        Stop-Setup "Installing $Name failed (winget exit code $LASTEXITCODE)."
    }
    Update-SessionPath
}

function Install-IfMissing([string]$Command, [string]$Id, [string]$Name, [switch]$MachineScope) {
    if (Test-Command $Command) {
        Write-Note "$Name already installed"
    } else {
        Install-WingetPackage -Id $Id -Name $Name -MachineScope:$MachineScope
        if (-not (Test-Command $Command)) {
            Stop-Setup "$Name was installed but '$Command' is not on PATH yet. Close this window and run the setup again."
        }
    }
}

function Get-ExecutablePath([string]$Command) {
    # winget "portable" packages are symlinks in ...\WinGet\Links: return the real file.
    $path = (Get-Command $Command).Source
    $item = Get-Item $path
    if ($item.LinkType -and $item.Target) {
        $target = @($item.Target)[0]
        if (-not [IO.Path]::IsPathRooted($target)) { $target = Join-Path (Split-Path $path) $target }
        return $target
    }
    return $path
}

function Save-Download([string]$Url, [string]$Destination) {
    $dir = Split-Path $Destination
    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    Write-Note "downloading $Url"
    $tmp = "$Destination.download"
    Invoke-WebRequest -Uri $Url -OutFile $tmp -UseBasicParsing
    Move-Item -Force $tmp $Destination
}

# --------------------------------------------------------------------------- secrets / .env

function New-HexSecret([int]$Bytes = 32) {
    $buffer = New-Object byte[] $Bytes
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($buffer)
    return -join ($buffer | ForEach-Object { $_.ToString('x2') })
}

function New-FernetKey {
    $buffer = New-Object byte[] 32
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($buffer)
    return [Convert]::ToBase64String($buffer).Replace('+', '-').Replace('/', '_')
}

function Read-EnvFile([string]$Path) {
    $values = [ordered]@{}
    if (Test-Path $Path) {
        foreach ($line in [IO.File]::ReadAllLines($Path)) {
            if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$') { $values[$Matches[1]] = $Matches[2].Trim() }
        }
    }
    return $values
}

function Write-EnvFile([string]$Path, $Values, [string[]]$Header) {
    $lines = @() + $Header
    foreach ($key in $Values.Keys) { $lines += "$key=$($Values[$key])" }
    # UTF-8 without BOM: a BOM would corrupt the first key for django-environ
    [IO.File]::WriteAllLines($Path, [string[]]$lines, (New-Object Text.UTF8Encoding($false)))
}

function Protect-File([string]$Path) {
    # Only Administrators and SYSTEM (the services) may read it.
    & icacls $Path /inheritance:r /grant:r '*S-1-5-32-544:F' '*S-1-5-18:F' | Out-Null
}

function Read-Value([string]$Prompt, [string]$Default = '') {
    $suffix = ''
    if ($Default) { $suffix = " [$Default]" }
    $answer = Read-Host "$Prompt$suffix"
    if ([string]::IsNullOrWhiteSpace($answer)) { return $Default }
    return $answer.Trim()
}

function Read-Secret([string]$Prompt) {
    $secure = Read-Host $Prompt -AsSecureString
    $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try { return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr) }
}

function Read-YesNo([string]$Prompt, [bool]$Default = $true) {
    $hint = 'y/N'
    if ($Default) { $hint = 'Y/n' }
    $answer = Read-Host "$Prompt ($hint)"
    if ([string]::IsNullOrWhiteSpace($answer)) { return $Default }
    return $answer.Trim().ToLower().StartsWith('y')
}

# --------------------------------------------------------------------------- PostgreSQL

$PostgresPackage = 'PostgreSQL.PostgreSQL.16'
$PostgresService = 'postgresql-x64-16'

function Find-PostgresBin {
    $candidates = Get-ChildItem 'C:\Program Files\PostgreSQL\*\bin\psql.exe' -ErrorAction SilentlyContinue |
        Sort-Object { [int]($_.Directory.Parent.Name -replace '\D', '') } -Descending
    if ($candidates) { return @($candidates)[0].Directory.FullName }
    if (Test-Command 'psql') { return Split-Path (Get-Command 'psql').Source }
    return $null
}

function Install-Postgres([string]$SuperPassword) {
    # The EDB installer's unattended mode. pgAdmin and Stack Builder are left out (not needed).
    $override = "--mode unattended --unattendedmodeui none --superpassword `"$SuperPassword`" " +
        "--serverport 5432 --servicename $PostgresService --disable-components pgAdmin,stackbuilder"
    Install-WingetPackage -Id $PostgresPackage -Name 'PostgreSQL 16' -Override $override
    if (-not (Wait-Port 5432 120)) { Stop-Setup 'PostgreSQL was installed but is not answering on port 5432.' }
}

function Invoke-Psql([string]$Bin, [string]$User, [string]$Password, [string]$Sql, [string]$Database = 'postgres') {
    # PowerShell 5.1: redirecting a native program's stderr under 'Stop' throws; use 'Continue' here
    $ErrorActionPreference = 'Continue'
    $env:PGPASSWORD = $Password
    try {
        $out = & (Join-Path $Bin 'psql.exe') -h 127.0.0.1 -p 5432 -U $User -d $Database -v ON_ERROR_STOP=1 -tAc $Sql 2>&1
        if ($LASTEXITCODE -ne 0) { throw "psql failed: $out" }
        return ($out | Out-String).Trim()
    } finally {
        Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue
    }
}

function Initialize-AppDatabase {
    param([string]$Bin, [string]$SuperUser, [string]$SuperPassword, [string]$Role,
        [string]$RolePassword, [string]$Database, [switch]$CreateDb)
    # Role and database for the app; re-running keeps the data and re-syncs the password.
    $extra = ''
    if ($CreateDb) { $extra = ' CREATEDB' }   # pytest creates a test database
    $exists = Invoke-Psql $Bin $SuperUser $SuperPassword "SELECT 1 FROM pg_roles WHERE rolname = '$Role'"
    if ($exists -eq '1') {
        Invoke-Psql $Bin $SuperUser $SuperPassword "ALTER ROLE $Role WITH LOGIN PASSWORD '$RolePassword'$extra" | Out-Null
        Write-Note "database role '$Role' exists (password synced)"
    } else {
        Invoke-Psql $Bin $SuperUser $SuperPassword "CREATE ROLE $Role WITH LOGIN PASSWORD '$RolePassword'$extra" | Out-Null
        Write-Note "created database role '$Role'"
    }
    $dbExists = Invoke-Psql $Bin $SuperUser $SuperPassword "SELECT 1 FROM pg_database WHERE datname = '$Database'"
    if ($dbExists -ne '1') {
        Invoke-Psql $Bin $SuperUser $SuperPassword "CREATE DATABASE $Database OWNER $Role ENCODING 'UTF8'" | Out-Null
        Write-Note "created database '$Database'"
    } else {
        Write-Note "database '$Database' exists (kept)"
    }
}

function Resolve-PostgresAdmin([string]$SavedPasswordFile) {
    # Returns @{ User; Password } for the PostgreSQL admin ('postgres') account.
    # Installs PostgreSQL 16 when there is none, with a generated password saved to
    # $SavedPasswordFile (re-runs read it from there instead of asking).
    $saved = $null
    if (Test-Path $SavedPasswordFile) { $saved = ([IO.File]::ReadAllText($SavedPasswordFile)).Trim() }

    $service = Get-Service 'postgresql*' -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($service -and -not (Test-Port 5432)) {
        Write-Note "starting $($service.Name)"
        Set-Service $service.Name -StartupType Automatic
        Start-Service $service.Name
        if (-not (Wait-Port 5432 60)) { Stop-Setup "$($service.Name) did not start on port 5432." }
    }
    if (Test-Port 5432) {
        if ($saved) { return @{ User = 'postgres'; Password = $saved } }
        Write-Note 'a PostgreSQL server is already running on port 5432; it will be used'
        $user = Read-Value '    PostgreSQL admin user' 'postgres'
        $password = Read-Secret "    Password for PostgreSQL user '$user'"
        return @{ User = $user; Password = $password }
    }

    $password = New-HexSecret 16
    $dir = Split-Path $SavedPasswordFile
    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    [IO.File]::WriteAllText($SavedPasswordFile, $password)
    Protect-File $SavedPasswordFile
    Install-Postgres $password
    Write-Note "PostgreSQL admin password saved to $SavedPasswordFile"
    return @{ User = 'postgres'; Password = $password }
}

# --------------------------------------------------------------------------- Redis

function Install-Redis {
    if (Test-Port 6379) { Write-Note 'Redis-compatible server already running on port 6379'; return }
    $service = Get-Service 'Memurai*', 'Redis*' -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $service) {
        # Memurai: the maintained Redis-compatible server for Windows (installs a service on 6379)
        Install-WingetPackage -Id 'Memurai.MemuraiDeveloper' -Name 'Memurai (Redis for Windows)'
        $service = Get-Service 'Memurai*' -ErrorAction SilentlyContinue | Select-Object -First 1
    }
    if ($service) {
        Set-Service $service.Name -StartupType Automatic
        Start-Service $service.Name
    }
    if (-not (Wait-Port 6379 60)) { Stop-Setup 'Redis/Memurai is not answering on port 6379.' }
}

# --------------------------------------------------------------------------- app

function Get-NativeOutput([scriptblock]$Block) {
    # Run a program and return its stdout (stderr discarded) without PowerShell 5.1 turning
    # stderr lines into errors. $LASTEXITCODE is set as usual.
    $ErrorActionPreference = 'Continue'
    $out = & $Block 2>$null
    return (($out | Out-String).Trim())
}

function Invoke-Checked([string]$What, [scriptblock]$Block) {
    & $Block
    if ($LASTEXITCODE -ne 0) { Stop-Setup "$What failed (exit code $LASTEXITCODE). See the messages above." }
}

function Protect-Folder([string]$Path) {
    # Administrators and SYSTEM only, inherited by everything inside (payslips, backups, keys).
    & icacls $Path /inheritance:r /grant:r '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-18:(OI)(CI)F' /Q | Out-Null
}
