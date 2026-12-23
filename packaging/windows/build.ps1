# Builds IntelliDocs's Windows installer: the React app, the three Go programs,
# the frozen AI service, the PostgreSQL binaries, the migrations and the
# synthetic sample documents, staged as installed, then compiled with Inno
# Setup into IntelliDocs-Setup-<version>.exe beside a SHA256SUMS file.
#
#   .\packaging\windows\build.ps1 -Version 2026.11.29.1 -Python <python 3.10> [-PostgresZip <zip>] [-Iscc <ISCC.exe>] [-SelfTest]
#
# -PostgresDir <folder> takes bin, lib and share from a PostgreSQL 18 already
# on the machine instead of the pinned download: for a local test build only
# (a release always uses fetch-postgres.ps1). Nothing in that folder changes.
#
# Run from anywhere; everything goes under -Out (default dist\windows). The
# release workflow (.github/workflows/release.yml) runs the same script. See
# docs/desktop.md.
param(
    [string] $Version = "0.0.0-dev",
    [string] $Python = "python",
    [string] $Out = "",
    [string] $PostgresZip = "",
    [string] $PostgresDir = "",
    [string] $Iscc = "",
    # Runs the staged intellidocs.exe --selftest before making the installer.
    [switch] $SelfTest
)
# Every cmdlet stops the build on an error; a native tool's success is its
# exit code (Check). "Stop" for native tools too would end the build at the
# first warning npm or pip writes to stderr, in Windows PowerShell 5.1
# whenever the output is redirected.
$ErrorActionPreference = "Continue"
$PSDefaultParameterValues = @{ "*:ErrorAction" = "Stop" }
$here = $PSScriptRoot
$repo = (Resolve-Path (Join-Path $here "..\..")).Path
if ($Out -eq "") { $Out = Join-Path $repo "dist\windows" }
New-Item -ItemType Directory -Force -Path $Out | Out-Null
$Out = (Resolve-Path $Out).Path
$stage = Join-Path $Out "stage"
$plain = $Version.TrimStart("v")

function Step($what) { Write-Host "`n== $what" }
function Check($what) { if ($LASTEXITCODE -ne 0) { throw "$what failed (exit $LASTEXITCODE)" } }

if (Test-Path $stage) { Remove-Item -Recurse -Force $stage }
New-Item -ItemType Directory -Path $stage | Out-Null

Step "Python is 3.10"
$pyver = & $Python -c "import sys; print('%d.%d' % sys.version_info[:2])"
Check "python"
if ($pyver -ne "3.10") { throw "the AI service is frozen with Python 3.10; $Python is $pyver" }

Step "The React app"
Push-Location (Join-Path $repo "frontend")
try {
    npm ci --no-audit --no-fund --prefer-offline; Check "npm ci"
    npm run build; Check "npm run build"
}
finally { Pop-Location }
Copy-Item -Recurse (Join-Path $repo "frontend\dist") (Join-Path $stage "web")

Step "The Go programs"
Push-Location (Join-Path $repo "backend")
try {
    $env:CGO_ENABLED = "0"
    $ld = "-s -w -X main.version=$plain"
    go build -trimpath -ldflags $ld -o (Join-Path $stage "intellidocs-api.exe") ./cmd/server; Check "go build server"
    go build -trimpath -ldflags $ld -o (Join-Path $stage "intellidocsctl.exe") ./cmd/intellidocsctl; Check "go build intellidocsctl"
    go build -trimpath -ldflags "$ld -H windowsgui" -o (Join-Path $stage "intellidocs.exe") ./cmd/desktop; Check "go build desktop"
}
finally { Pop-Location }
Copy-Item (Join-Path $repo "backend\cmd\desktop\icon.ico") (Join-Path $stage "intellidocs.ico")

Step "The AI service, frozen"
$venv = Join-Path $Out "pyenv"
if (-not (Test-Path (Join-Path $venv "Scripts\python.exe"))) {
    & $Python -m venv $venv; Check "venv"
}
$vpy = Join-Path $venv "Scripts\python.exe"
& $vpy -m pip install --disable-pip-version-check --quiet -r (Join-Path $repo "scripts\requirements.txt") -r (Join-Path $here "build-requirements.txt")
Check "pip install"
# The tray and window use the Go-embedded ICO. Explorer and Installed apps
# read the launcher's Windows icon resource instead.
& $vpy -c "import sys; from PyInstaller.utils.win32.icon import CopyIcons_FromIco; CopyIcons_FromIco(sys.argv[1], sys.argv[2:])" `
    (Join-Path $stage "intellidocs.exe") (Join-Path $stage "intellidocs.ico")
Check "launcher icon"
& $vpy -m PyInstaller --noconfirm --clean --distpath (Join-Path $Out "pyi-dist") --workpath (Join-Path $Out "pyi-build") (Join-Path $here "intellidocs-ai.spec")
Check "pyinstaller"
Copy-Item -Recurse (Join-Path $Out "pyi-dist\ai-service") (Join-Path $stage "ai-service")
# The digests the shipped release was evaluated with, for the About page.
Push-Location (Join-Path $repo "scripts\src")
try {
    $models = & $vpy -m evals.history --evaluated-models; Check "evaluated models"
}
finally { Pop-Location }
[System.IO.File]::WriteAllText((Join-Path $stage "ai-service\evaluated-models.json"), ($models -join "`n"))
& (Join-Path $stage "ai-service\intellidocs-ai.exe") --check; Check "intellidocs-ai --check"

Step "PostgreSQL"
if ($PostgresDir -ne "") {
    $ver = & (Join-Path $PostgresDir "bin\postgres.exe") --version
    if ($ver -notmatch "PostgreSQL\) 18\.") { throw "$PostgresDir is not PostgreSQL 18: $ver" }
    Write-Host "Local test build: PostgreSQL from $PostgresDir ($ver), not the pinned download"
    foreach ($part in "bin", "lib", "share") {
        Copy-Item -Recurse (Join-Path $PostgresDir $part) (Join-Path $stage "pgsql\$part")
    }
    Copy-Item (Join-Path $PostgresDir "*license*.txt") (Join-Path $stage "pgsql")
}
else {
    $pgArgs = @{ Dest = (Join-Path $stage "pgsql") }
    if ($PostgresZip -ne "") { $pgArgs.Zip = $PostgresZip }
    & (Join-Path $here "fetch-postgres.ps1") @pgArgs
}
if (-not (Test-Path (Join-Path $stage "pgsql\server_license.txt"))) { throw "PostgreSQL has no server_license.txt" }

Step "Migrations, role scripts, samples, notices"
$db = Join-Path $stage "db"
New-Item -ItemType Directory -Path $db | Out-Null
Copy-Item -Recurse (Join-Path $repo "db\migrations") (Join-Path $db "migrations")
Copy-Item (Join-Path $repo "db\api_role.sql"), (Join-Path $repo "db\ai_service_role.sql") $db
$samples = Join-Path $stage "samples"
Copy-Item -Recurse (Join-Path $repo "scripts\evals\dataset\documents") $samples
[System.IO.File]::WriteAllText((Join-Path $samples "README.txt"),
    "These documents are synthetic: made up for testing, about people who do not exist.`r`nUpload one in IntelliDocs to see how it reads a document.`r`n")
Copy-Item (Join-Path $here "THIRD-PARTY-NOTICES.txt") $stage
# Fails when a bundled package has no licence file.
& $vpy (Join-Path $here "collect_licences.py") --out (Join-Path $stage "licenses"); Check "licence texts"
Copy-Item (Join-Path $here "before-install.txt") (Join-Path $stage "README.txt")

if ($SelfTest) {
    Step "Self-test of the staged program"
    $p = Start-Process -FilePath (Join-Path $stage "intellidocs.exe") -ArgumentList "--selftest" -Wait -PassThru -NoNewWindow
    if ($p.ExitCode -ne 0) { throw "intellidocs.exe --selftest failed (exit $($p.ExitCode))" }
    # An installed copy's database from an earlier release, upgraded: each
    # fixture must keep its data (docs/adr/0014-desktop-release.md).
    foreach ($fixture in Get-ChildItem (Join-Path $repo "db\upgrade-fixtures") -Filter "*.sql") {
        Step "Upgrade self-test from $($fixture.Name)"
        $p = Start-Process -FilePath (Join-Path $stage "intellidocs.exe") -ArgumentList "--selftest", "--upgrade-from", "`"$($fixture.FullName)`"" -Wait -PassThru -NoNewWindow
        if ($p.ExitCode -ne 0) { throw "intellidocs.exe --selftest --upgrade-from $($fixture.Name) failed (exit $($p.ExitCode))" }
    }
}

Step "The installer"
if ($Iscc -eq "") {
    $cmd = Get-Command ISCC.exe -ErrorAction SilentlyContinue
    if ($cmd) { $Iscc = $cmd.Source }
    else {
        foreach ($c in "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe", "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe") {
            if (Test-Path $c) { $Iscc = $c; break }
        }
    }
}
if ($Iscc -eq "") { throw "Inno Setup 6 (ISCC.exe) not found; pass -Iscc" }
& $Iscc /Q "/DAppVersion=$plain" "/DStageDir=$stage" "/DOutDir=$Out" (Join-Path $here "intellidocs.iss"); Check "ISCC"

$setup = Join-Path $Out "IntelliDocs-Setup-$plain.exe"
$hash = (Get-FileHash -Algorithm SHA256 $setup).Hash.ToLowerInvariant()
[System.IO.File]::WriteAllText((Join-Path $Out "SHA256SUMS"), "$hash  IntelliDocs-Setup-$plain.exe`n")
Write-Host "`nBuilt $setup`nSHA-256 $hash"
