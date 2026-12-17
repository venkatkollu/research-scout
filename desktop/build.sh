#!/usr/bin/env bash
# Build the Linux desktop app (AppImage).
#
#   desktop/build.sh              # release bundle -> desktop/src-tauri/target/release/bundle/appimage/
#   desktop/build.sh --debug      # fast: debug binary, no bundling
#
# Steps: frontend (desktop mode) -> PyInstaller backend -> stage resources -> tauri build.
set -euo pipefail

# A stray PYTHONPATH (another interpreter's site-packages) leaks into the
# frozen analysis and breaks it — the build only trusts the project venv.
unset PYTHONPATH

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

echo "==> 1/4  frontend (desktop mode: API served same-origin)"
npm --prefix frontend run build:desktop

echo "==> 2/4  backend (PyInstaller onedir)"
cd backend
if [[ ! -x .venv/bin/python ]]; then
  uv sync
fi
if command -v uv >/dev/null 2>&1; then
  uv pip install --python .venv/bin/python -q pyinstaller
else
  .venv/bin/python -m pip install -q pyinstaller
fi
rm -rf build dist/research-scout dist/research-scout.spec
.venv/bin/python -m PyInstaller --noconfirm --clean --onedir \
  --name research-scout \
  --paths . \
  --collect-submodules uvicorn \
  --add-data "../frontend/dist:frontend/dist" \
  --add-data "scripts/find_emails.py:scripts" \
  scripts/frozen_app.py
cd "$ROOT"

echo "==> 3/4  stage the backend into the Tauri resources"
rm -rf desktop/src-tauri/resources/backend
mkdir -p desktop/src-tauri/resources
cp -r backend/dist/research-scout desktop/src-tauri/resources/backend

echo "==> 4/4  tauri build"
cd desktop
if [[ ! -d node_modules ]]; then
  npm install
fi
npx tauri build "$@"

echo
echo "Artifacts:"
find src-tauri/target/release/bundle -maxdepth 3 -type f \
  \( -name "*.AppImage" -o -name "*.deb" -o -name "*.rpm" \) -exec ls -lh {} \;
