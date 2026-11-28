$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

Write-Host "==> Starting EKMS..." -ForegroundColor Cyan

# 1. Ensure env files exist
if (-not (Test-Path "$Root\backend\.env")) {
    Copy-Item "$Root\backend\.env.example" "$Root\backend\.env"
    Write-Host "[!] Created backend/.env from .env.example — fill in SUPABASE_* and GEMINI_API_KEY before using live APIs." -ForegroundColor Yellow
}
if (-not (Test-Path "$Root\frontend\.env")) {
    Copy-Item "$Root\frontend\.env.example" "$Root\frontend\.env"
    Write-Host "[!] Created frontend/.env from .env.example." -ForegroundColor Yellow
}

# 2. Backend venv & dependencies
if (-not (Test-Path "$Root\.venv\Scripts\python.exe")) {
    Write-Host "==> Creating Python virtual environment..." -ForegroundColor Cyan
    python -m venv "$Root\.venv"
    & "$Root\.venv\Scripts\python.exe" -m pip install -r "$Root\backend\requirements.txt"
}

# 3. Frontend dependencies
if (-not (Test-Path "$Root\frontend\node_modules")) {
    Write-Host "==> Installing frontend dependencies..." -ForegroundColor Cyan
    Push-Location "$Root\frontend"
    npm install
    Pop-Location
}

# 4. Seed demo data (idempotent — skips if query data already exists)
Write-Host "==> Seeding demo data (if database is empty)..." -ForegroundColor Cyan
try {
    & "$Root\.venv\Scripts\python.exe" "$Root\backend\seed_demo.py"
} catch {
    Write-Host "[!] Seed skipped (configure backend/.env and run supabase/all_migrations.sql first if needed)." -ForegroundColor Yellow
}

# 5. Start FastAPI backend in background and Vite frontend in foreground
Write-Host "==> Launching FastAPI (http://127.0.0.1:8008) & Vite (http://localhost:5173)..." -ForegroundColor Green
$BackendProc = Start-Process -FilePath "$Root\.venv\Scripts\python.exe" `
    -ArgumentList "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8008", "--reload" `
    -WorkingDirectory "$Root\backend" -PassThru -NoNewWindow

try {
    Push-Location "$Root\frontend"
    npm run dev
} finally {
    Pop-Location
    if ($BackendProc -and -not $BackendProc.HasExited) {
        Stop-Process -Id $BackendProc.Id -Force -ErrorAction SilentlyContinue
    }
}
