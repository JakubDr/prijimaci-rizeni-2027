$ErrorActionPreference = "Stop"

Set-Location (Resolve-Path (Join-Path $PSScriptRoot ".."))

if (Test-Path ".env.docker") {
    throw ".env.docker already exists. It was left unchanged. Delete it manually only if you intend to generate new credentials."
}

$python = ".\.venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    throw "Project virtual environment was not found at .venv. Run this script from the prepared project."
}

$secretKey = (& $python -c "import secrets; print(secrets.token_urlsafe(48))").Trim()
$dbPassword = (& $python -c "import secrets; print(secrets.token_urlsafe(32))").Trim()

if ($LASTEXITCODE -ne 0 -or $secretKey.Length -lt 32 -or $dbPassword.Length -lt 32) {
    throw "Could not generate secure local credentials."
}

@"
APP_ENV=development
SECRET_KEY=$secretKey
POSTGRES_DB=prijimaci
POSTGRES_USER=prijimaci
POSTGRES_PASSWORD=$dbPassword
MAX_UPLOAD_SIZE_MB=10
MAX_FILES_PER_USER=5
ALLOWED_HOSTS=localhost,127.0.0.1
"@ | Set-Content -Path ".env.docker" -Encoding ascii

Write-Host "Created .env.docker with fresh random local credentials." -ForegroundColor Green
Write-Host "This file is ignored by Git. Do not upload or share it." -ForegroundColor Yellow
