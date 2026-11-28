#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

echo "==> Starting EKMS..."

if [ ! -f "$ROOT/backend/.env" ]; then
  cp "$ROOT/backend/.env.example" "$ROOT/backend/.env"
  echo "[!] Created backend/.env from .env.example — fill in SUPABASE_* and GEMINI_API_KEY."
fi

if [ ! -f "$ROOT/frontend/.env" ]; then
  cp "$ROOT/frontend/.env.example" "$ROOT/frontend/.env"
  echo "[!] Created frontend/.env from .env.example."
fi

if [ ! -x "$ROOT/.venv/bin/python" ]; then
  echo "==> Creating Python virtual environment..."
  python3 -m venv "$ROOT/.venv"
  "$ROOT/.venv/bin/python" -m pip install -r "$ROOT/backend/requirements.txt"
fi

if [ ! -d "$ROOT/frontend/node_modules" ]; then
  echo "==> Installing frontend dependencies..."
  (cd "$ROOT/frontend" && npm install)
fi

echo "==> Seeding demo data (if database is empty)..."
"$ROOT/.venv/bin/python" "$ROOT/backend/seed_demo.py" || \
  echo "[!] Seed skipped (configure backend/.env and run supabase/all_migrations.sql first if needed)."

echo "==> Launching FastAPI (http://127.0.0.1:8008) & Vite (http://localhost:5173)..."
(cd "$ROOT/backend" && "$ROOT/.venv/bin/python" -m uvicorn app.main:app --host 127.0.0.1 --port 8008 --reload) &
BACKEND_PID=$!
trap 'kill "$BACKEND_PID" 2>/dev/null || true' EXIT

(cd "$ROOT/frontend" && npm run dev)
