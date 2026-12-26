#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "Starting da'vinci backend (FastAPI + AG-UI 1.0)..."
cd "$ROOT_DIR/backend"
if [ ! -d ".venv" ]; then
  python3 -m venv .venv
fi
source .venv/bin/activate
pip install -q -r requirements.txt
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload &
BACKEND_PID=$!

echo "Starting da'vinci frontend (React + Vite + ECharts)..."
cd "$ROOT_DIR/frontend"
if [ ! -d "node_modules" ]; then
  npm install
fi
npm run dev &
FRONTEND_PID=$!

trap "kill $BACKEND_PID $FRONTEND_PID 2>/dev/null || true" EXIT

echo ""
echo "da'vinci is running:"
echo "  UI:      http://localhost:5173"
echo "  AG-UI:   http://127.0.0.1:8000/api/ag-ui"
echo "  Health:  http://127.0.0.1:8000/api/health"
echo ""
wait
