# Nightly backup for a Windows install (setup-prod.bat schedules it at 01:30 as SYSTEM).
# Database dump (pg_dump custom format) + the uploaded/generated files (FILE_STORAGE_ROOT).
# Copy the backups folder to another machine as well, and keep backend\.env with it
# (separately and securely): the database is useless without the encryption keys in it.
#
#   powershell -ExecutionPolicy Bypass -File deploy\windows\backup.ps1 [-Destination D:\Backups] [-KeepDays 30]

param(
    [string]$DataDir = 'C:\ProgramData\Payrolls',
    [string]$Destination = '',
    [int]$KeepDays = 30
)

. (Join-Path $PSScriptRoot 'common.ps1')
if (-not $Destination) { $Destination = Join-Path $DataDir 'backups' }
New-Item -ItemType Directory -Force -Path $Destination | Out-Null
$stamp = Get-Date -Format 'yyyy-MM-dd_HHmm'
$log = Join-Path $DataDir 'logs\backup.log'
function Write-Log([string]$Text) {
    $line = "[$stamp] $Text"
    Write-Host $line
    Add-Content -Path $log -Value $line -Encoding ascii
}

try {
    $cfg = Read-EnvFile (Join-Path $BackendDir '.env')
    $pgBin = Find-PostgresBin
    if (-not $pgBin) { throw 'pg_dump not found' }

    Write-Log 'database'
    $dump = Join-Path $Destination "db_$stamp.dump"
    $env:PGPASSWORD = $cfg['POSTGRES_PASSWORD']
    & (Join-Path $pgBin 'pg_dump.exe') -h 127.0.0.1 -U payrolls -d payrolls -Fc -f $dump
    Remove-Item Env:PGPASSWORD
    if ($LASTEXITCODE -ne 0) { throw "pg_dump failed with exit code $LASTEXITCODE" }

    Write-Log 'files'
    $archive = Join-Path $Destination "files_$stamp.tar.gz"
    $filesDir = $cfg['FILE_STORAGE_ROOT']
    if (-not $filesDir) { $filesDir = Join-Path $DataDir 'files' }
    & tar.exe -czf $archive -C $filesDir .
    if ($LASTEXITCODE -ne 0) { throw "tar failed with exit code $LASTEXITCODE" }

    Write-Log "removing backups older than $KeepDays days"
    Get-ChildItem $Destination -File | Where-Object {
        ($_.Name -like 'db_*.dump' -or $_.Name -like 'files_*.tar.gz') -and
        $_.LastWriteTime -lt (Get-Date).AddDays(-$KeepDays)
    } | Remove-Item -Force
    Write-Log 'done'
} catch {
    Write-Log "FAILED: $_"
    exit 1
}
