#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

echo "▶ Starting OpenGISKZ backend (http://127.0.0.1:8000)..."
(
  cd "$ROOT_DIR/backend"
  exec .venv/bin/uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
) &
BACK_PID=$!

echo "▶ Starting OpenGISKZ frontend (http://localhost:5173)..."
(
  cd "$ROOT_DIR/frontend"
  exec npm run dev -- --host 0.0.0.0
) &
FRONT_PID=$!

trap 'kill "$BACK_PID" "$FRONT_PID" 2>/dev/null || true' EXIT INT TERM
wait
