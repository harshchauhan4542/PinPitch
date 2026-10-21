# Build and deploy Pinpitch to Google Cloud Run using the values in .env.production.
#   powershell -ExecutionPolicy Bypass -File deploy\deploy.ps1
param([string]$Project = "pinpitch", [string]$Region = "asia-southeast1", [string]$Service = "pinpitch")
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
$gcloud = (Get-Command gcloud -ErrorAction SilentlyContinue).Source
if (-not $gcloud) { $gcloud = "$env:LOCALAPPDATA\Google\Cloud SDK\google-cloud-sdk\bin\gcloud.cmd" }
$envFile = Join-Path ([IO.Path]::GetTempPath()) "pinpitch-env-$([guid]::NewGuid()).yaml"
& "$root\.venv\Scripts\python.exe" "$root\deploy\env_to_yaml.py" "$root\.env.production" $envFile
try {
    Set-Location $root
    & $gcloud run deploy $Service --source . --project=$Project --region=$Region `
        --service-account="pinpitch-app@$Project.iam.gserviceaccount.com" --allow-unauthenticated `
        --timeout=1800 --concurrency=20 --cpu=1 --memory=512Mi --min-instances=0 --max-instances=2 `
        --env-vars-file=$envFile --quiet
} finally {
    Remove-Item $envFile -ErrorAction SilentlyContinue
}
