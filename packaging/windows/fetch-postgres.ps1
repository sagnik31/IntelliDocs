# Fetches the PostgreSQL binaries the desktop build bundles: one pinned
# 18.x release from EnterpriseDB's binaries page, checked against the
# SHA-256 committed here (EnterpriseDB publishes the same value beside the
# zip), then unpacked keeping only what the launcher runs: bin, lib, share.
#
#   .\fetch-postgres.ps1 -Dest <folder>            download, check, unpack
#   .\fetch-postgres.ps1 -Dest <folder> -Zip <f>   use a zip already downloaded
#
# To move to a newer 18.x: change $Version and $Sha256 together, from
# https://www.enterprisedb.com/download-postgresql-binaries and the .sha256
# file beside the zip. See docs/desktop.md.
param(
    [Parameter(Mandatory = $true)] [string] $Dest,
    [string] $Zip = ""
)
$ErrorActionPreference = "Stop"

$Version = "18.7-2"
$Sha256 = "74f3740a2e7844118857f297c2067d226f8f2b0652de96022ce54bb27cd60a79"
$Name = "postgresql-$Version-windows-x64-binaries.zip"
$Url = "https://get.enterprisedb.com/postgresql/$Name"

if (Test-Path (Join-Path $Dest "bin\postgres.exe")) {
    Write-Host "PostgreSQL is already in $Dest"
    exit 0
}

# The download and the unpacking each get a new empty folder of their own.
$work = Join-Path ([System.IO.Path]::GetTempPath()) ("intellidocs-pg-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $work | Out-Null
try {
    if ($Zip -eq "") {
        $Zip = Join-Path $work $Name
        Write-Host "Downloading $Url"
        $ProgressPreference = "SilentlyContinue"  # the progress bar slows the download tenfold
        Invoke-WebRequest -Uri $Url -OutFile $Zip -UseBasicParsing
    }
    $got = (Get-FileHash -Algorithm SHA256 -Path $Zip).Hash.ToLowerInvariant()
    if ($got -ne $Sha256) {
        throw "SHA-256 of $Zip is $got, not the pinned $Sha256"
    }
    Write-Host "SHA-256 matches ($Sha256)"

    $unpacked = Join-Path $work "unpacked"
    Expand-Archive -Path $Zip -DestinationPath $unpacked
    $pgsql = Join-Path $unpacked "pgsql"
    New-Item -ItemType Directory -Force -Path $Dest | Out-Null
    foreach ($part in "bin", "lib", "share") {
        Copy-Item -Recurse -Force -Path (Join-Path $pgsql $part) -Destination (Join-Path $Dest $part)
    }
    # pgAdmin and Stack Builder are not part of the bundle; neither are the
    # headers, the docs or the debug symbols.
    $license = Get-ChildItem -Path $pgsql -Filter "*.txt" -File -ErrorAction SilentlyContinue
    foreach ($f in $license) { Copy-Item $f.FullName (Join-Path $Dest $f.Name) }
    foreach ($tool in "initdb.exe", "pg_ctl.exe", "postgres.exe", "pg_dump.exe", "pg_restore.exe") {
        if (-not (Test-Path (Join-Path $Dest "bin\$tool"))) { throw "the zip has no bin\$tool" }
    }
    Write-Host "PostgreSQL $Version unpacked to $Dest"
}
finally {
    Remove-Item -Recurse -Force -Path $work -ErrorAction SilentlyContinue
}
