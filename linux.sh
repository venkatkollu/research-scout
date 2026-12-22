#!/usr/bin/env bash
# Start the Research Scout API and web app together. Ctrl-C stops both.
set -euo pipefail
cd "$(dirname "$0")"

API_PORT="${API_PORT:-8000}"
WEB_PORT="${WEB_PORT:-5173}"

if [ ! -x backend/.venv/bin/uvicorn ]; then
  echo "backend/.venv is missing or incomplete. Run: make install" >&2
  exit 1
fi

if [ ! -d frontend/node_modules ]; then
  echo "frontend/node_modules is missing. Run: make install" >&2
  exit 1
fi

port_busy() {
  if command -v lsof >/dev/null 2>&1; then
    lsof -i "tcp:$1" -sTCP:LISTEN -t >/dev/null 2>&1
  else
    (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null
  fi
}

for port in "$API_PORT" "$WEB_PORT"; do
  if port_busy "$port"; then
    echo "Port $port is already in use. Stop that process or set API_PORT/WEB_PORT." >&2
    exit 1
  fi
done

# Job control gives each background job its own process group, so one kill
# takes down uvicorn's reloader and npm's whole vite tree — no orphans left on a port.
set -m

api_pid=""
web_pid=""

cleanup() {
  trap - EXIT INT TERM
  for pid in "$web_pid" "$api_pid"; do
    if [ -n "$pid" ]; then
      kill -TERM -- "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null || true
    fi
  done
  wait 2>/dev/null || true
}
trap cleanup EXIT
trap 'exit 130' INT TERM

echo "Starting API  on http://localhost:$API_PORT  (docs: /docs)"
echo "Starting web  on http://localhost:$WEB_PORT"
echo

(cd backend && env PYTHONPATH=. .venv/bin/uvicorn app.main:app --port "$API_PORT" --reload) &
api_pid=$!

# Let the dev server talk to whichever API port we actually started.
export VITE_API_BASE="${VITE_API_BASE:-http://127.0.0.1:$API_PORT}"
(cd frontend && npm run dev -- --port "$WEB_PORT" --strictPort) &
web_pid=$!

while kill -0 "$api_pid" 2>/dev/null && kill -0 "$web_pid" 2>/dev/null; do
  sleep 1
done

echo >&2
echo "One of the servers stopped; shutting the other down." >&2
exit 1
