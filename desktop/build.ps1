# Build the Windows desktop app (.msi + NSIS installer).
#
#   desktop\build.ps1             # release bundle -> desktop\src-tauri\target\release\bundle\{msi,nsis}
#   desktop\build.ps1 -Debug      # fast: debug binary, no bundling
#
# Requires: Node 20+, uv (or Python 3.12 with the backend venv), Rust (rustup).
param([switch]$Debug)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

Write-Host "==> 1/4  frontend (desktop mode: API served same-origin)"
npm --prefix frontend run build:desktop
if ($LASTEXITCODE -ne 0) { throw "frontend build failed" }

Write-Host "==> 2/4  backend (PyInstaller onedir)"
Set-Location (Join-Path $Root "backend")
if (-not (Test-Path ".venv")) { uv sync }
uv pip install --python (Join-Path (Get-Location) ".venv\Scripts\python.exe") -q pyinstaller
if ($LASTEXITCODE -ne 0) { throw "pyinstaller install failed" }
Remove-Item -Recurse -Force "build", "dist\research-scout", "dist\research-scout.spec" -ErrorAction SilentlyContinue
# NOTE: PyInstaller's --add-data separator is ";" on Windows.
& .\.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean --onedir `
  --name research-scout `
  --paths . `
  --collect-submodules uvicorn `
  --add-data "..\frontend/dist;frontend/dist" `
  --add-data "scripts\find_emails.py;scripts" `
  scripts\frozen_app.py
if ($LASTEXITCODE -ne 0) { throw "pyinstaller build failed" }
Set-Location $Root

Write-Host "==> 3/4  stage the backend into the Tauri resources"
$stage = Join-Path $Root "desktop\src-tauri\resources\backend"
if (Test-Path $stage) { Remove-Item -Recurse -Force $stage }
New-Item -ItemType Directory -Force (Split-Path $stage) | Out-Null
Copy-Item -Recurse (Join-Path $Root "backend\dist\research-scout") $stage

Write-Host "==> 4/4  tauri build"
Set-Location (Join-Path $Root "desktop")
if (-not (Test-Path "node_modules")) { npm install }
if ($Debug) {
  npx tauri build --debug
} else {
  # Windows bundles: MSI + NSIS (config targets only lists the Linux AppImage).
  npx tauri build --bundles msi,nsis
}
if ($LASTEXITCODE -ne 0) { throw "tauri build failed" }

Write-Host ""
Write-Host "Artifacts:"
Get-ChildItem -Recurse "src-tauri\target\release\bundle" -Include *.msi,*.exe -ErrorAction SilentlyContinue |
  ForEach-Object { Write-Host ("  " + $_.FullName) }
