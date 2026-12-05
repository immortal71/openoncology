# Start the laptop worker: one Celery worker for every queue, plus Celery beat
# for the hourly stale-submission sweep and the daily retention job.
# Stop both with Ctrl+C. Jobs submitted while this is not running wait in Redis.
param(
    [string]$Root = "C:\openoncology-worker"
)
$ErrorActionPreference = "Stop"
$Repo = Resolve-Path (Join-Path $PSScriptRoot "..\..")
$envFile = Join-Path $PSScriptRoot "worker.env"
if (-not (Test-Path $envFile)) {
    throw "Missing $envFile. Run setup.ps1 first, then fill it in."
}

foreach ($line in Get-Content $envFile) {
    $trimmed = $line.Trim()
    if ($trimmed -eq "" -or $trimmed.StartsWith("#")) { continue }
    $name, $value = $trimmed -split "=", 2
    Set-Item -Path "Env:$($name.Trim())" -Value $value.Trim()
}
foreach ($required in "DATABASE_URL", "REDIS_URL", "SECRET_KEY", "MINIO_ENDPOINT") {
    if (-not (Get-Item "Env:$required" -ErrorAction SilentlyContinue).Value) {
        throw "$required is empty in $envFile"
    }
}

$python = Join-Path $Root "venv\Scripts\python.exe"
$api = Join-Path $Repo "api"
$env:PYTHONPATH = "$api;$Repo"
$schedule = Join-Path $Root "celerybeat-schedule"

$beat = Start-Process -FilePath $python -WorkingDirectory $api -NoNewWindow -PassThru `
    -ArgumentList "-m", "celery", "-A", "workers.worker_all", "beat", "--loglevel=info", "--schedule", $schedule
try {
    & $python -m celery -A workers.worker_all worker `
        -Q genomic,ai,notify,gdpr --pool=solo --loglevel=info --hostname "laptop@%h"
} finally {
    if (-not $beat.HasExited) { Stop-Process -Id $beat.Id }
}
