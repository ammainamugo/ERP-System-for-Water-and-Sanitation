<#
  Database backup (v4.11.1).

    powershell -ExecutionPolicy Bypass -File scripts\backup.ps1                 # to .\backups
    powershell -ExecutionPolicy Bypass -File scripts\backup.ps1 -OutDir E:\bk   # somewhere else (another disk is better)

  Why not "pg_dump > backup.sql" in PowerShell: Windows PowerShell re-encodes redirected output as UTF-16, which psql cannot
  restore, and a dump that stops part-way still leaves a file that looks fine. This script writes a compressed custom-format
  dump INSIDE the database container, copies the bytes out unchanged, and checks the copy lists every table before it reports
  success. Backups contain customer names and phone numbers: keep them out of the project folder and off shared drives.

  Restore (into an EMPTY database):
    docker cp <file>.dump reporting-billing-system-db-1:/tmp/restore.dump
    docker exec reporting-billing-system-db-1 pg_restore -U billing -d billing --no-owner --clean --if-exists /tmp/restore.dump
#>
param(
    [string]$OutDir = (Join-Path $PSScriptRoot "..\backups"),
    [string]$Container = "reporting-billing-system-db-1",
    [int]$Keep = 14
)
$ErrorActionPreference = "Stop"

$user = (docker exec $Container sh -c 'echo $POSTGRES_USER').Trim()
$dbn  = (docker exec $Container sh -c 'echo $POSTGRES_DB').Trim()
if (-not $user -or -not $dbn) { throw "Could not read POSTGRES_USER / POSTGRES_DB from container $Container" }

New-Item -ItemType Directory -Force $OutDir | Out-Null
$stamp = Get-Date -Format "yyyy-MM-dd_HHmm"
$file  = Join-Path $OutDir "billing_$stamp.dump"
$tmp   = "/tmp/backup_$stamp.dump"

docker exec $Container pg_dump -U $user -d $dbn -Fc -Z 6 -f $tmp
if ($LASTEXITCODE -ne 0) { throw "pg_dump failed" }
docker cp "${Container}:$tmp" $file
if ($LASTEXITCODE -ne 0) { throw "docker cp failed" }

# verify: the archive's table of contents must read back and contain the data of every table in the live database
$tables = [int](docker exec $Container psql -U $user -d $dbn -tAc "SELECT count(*) FROM pg_tables WHERE schemaname NOT IN ('pg_catalog','information_schema')")
$data   = [int](docker exec $Container sh -c "pg_restore --list $tmp | grep -c ' TABLE DATA '")
docker exec $Container rm -f $tmp | Out-Null
if ($data -lt $tables) { Remove-Item $file; throw "Backup incomplete: $data table(s) of data in the dump, $tables in the database" }

$mb = [math]::Round((Get-Item $file).Length / 1MB, 1)
Write-Host "OK  $file  ($mb MB, $data of $tables tables)"

# keep the newest $Keep backups
Get-ChildItem $OutDir -Filter "billing_*.dump" | Sort-Object LastWriteTime -Descending | Select-Object -Skip $Keep | Remove-Item
