#!/usr/bin/env bash
# Runs the API and the Vite dev server together; Ctrl-C stops both.
set -euo pipefail
cd "$(dirname "$0")/.."

if [ ! -d backend/.venv ]; then
  echo "Backend environment missing. Run: make install" >&2
  exit 1
fi

cleanup() { kill 0 2>/dev/null || true; }
trap cleanup EXIT INT TERM

(cd backend && env PYTHONPATH=. .venv/bin/uvicorn app.main:app --port 8000 --reload) &
(cd frontend && npm run dev) &
wait
