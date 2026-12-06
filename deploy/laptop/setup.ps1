# One-time setup for the laptop worker on Windows.
# Installs nothing system-wide. It checks for Java 21+ and Python 3.12, downloads
# SnpEff and its GRCh38 database (about 2 GB) into $Root, and creates a Python
# virtual environment with the API's requirements.
param(
    [string]$Root = "C:\openoncology-worker",
    [string]$Database = "GRCh38.p14"
)
$ErrorActionPreference = "Stop"
$Repo = Resolve-Path (Join-Path $PSScriptRoot "..\..")

$java = Get-Command java -ErrorAction SilentlyContinue
if ($null -eq $java) {
    throw "Java not found. Install Java 21 first: winget install EclipseAdoptium.Temurin.21.JRE"
}
$python = Get-Command python -ErrorAction SilentlyContinue
if ($null -eq $python -or $python.Source -match "WindowsApps") {
    throw "Python not found. Install Python 3.12 first: winget install Python.Python.3.12"
}

New-Item -ItemType Directory -Force $Root | Out-Null

$jar = Join-Path $Root "snpEff\snpEff.jar"
if (-not (Test-Path $jar)) {
    $zip = Join-Path $Root "snpEff_latest_core.zip"
    Invoke-WebRequest "https://snpeff-public.s3.amazonaws.com/versions/snpEff_latest_core.zip" -OutFile $zip
    Expand-Archive $zip -DestinationPath $Root -Force
    Remove-Item $zip
}

Push-Location (Split-Path $jar)
try {
    & java -jar snpEff.jar download -v $Database
    if ($LASTEXITCODE -ne 0) {
        throw "SnpEff could not download $Database. List the GRCh38 names with: java -jar snpEff.jar databases | findstr GRCh38"
    }
} finally {
    Pop-Location
}

$venv = Join-Path $Root "venv"
if (-not (Test-Path $venv)) {
    & python -m venv $venv
}
& (Join-Path $venv "Scripts\python.exe") -m pip install --upgrade pip
& (Join-Path $venv "Scripts\python.exe") -m pip install -r (Join-Path $Repo "api\requirements.txt")

$envFile = Join-Path $PSScriptRoot "worker.env"
if (-not (Test-Path $envFile)) {
    Copy-Item (Join-Path $PSScriptRoot "worker.env.example") $envFile
}

Write-Host ""
Write-Host "Done. Set SNPEFF_JAR=$($jar -replace '\\','/') and SNPEFF_DATABASE=$Database in $envFile,"
Write-Host "fill in the values marked 'same as Render', then run deploy\laptop\start-worker.ps1."
