@echo off
setlocal
cd /d "%~dp0"

if not defined API_PORT set "API_PORT=8000"
if not defined WEB_PORT set "WEB_PORT=5173"

set "PYTHON=%~dp0backend\.venv\Scripts\python.exe"
if not exist "%PYTHON%" (
  echo Backend environment is missing. From this folder run:
  echo   cd backend ^&^& uv sync
  exit /b 1
)
"%PYTHON%" -c "import uvicorn" >nul 2>nul
if errorlevel 1 (
  echo Backend dependencies are incomplete. From this folder run:
  echo   cd backend ^&^& uv sync
  exit /b 1
)

if not exist "%~dp0frontend\node_modules" (
  echo Frontend dependencies are missing. From this folder run:
  echo   cd frontend ^&^& npm install
  exit /b 1
)

powershell -NoProfile -Command "$ports = @(%API_PORT%, %WEB_PORT%); $busy = Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object { $_.LocalPort -in $ports }; if ($busy) { $busy | Select-Object -ExpandProperty LocalPort -Unique; exit 1 }"
if errorlevel 1 (
  echo A default app port is already in use. Stop the other server or set API_PORT and WEB_PORT.
  exit /b 1
)

echo Starting API on http://localhost:%API_PORT% (docs: /docs)
echo Starting web on http://localhost:%WEB_PORT%
start "Research Scout API" /D "%~dp0backend" cmd /k "set PYTHONPATH=. && .venv\Scripts\python.exe -m uvicorn app.main:app --port %API_PORT% --reload"
start "Research Scout Web" /D "%~dp0frontend" cmd /k "set VITE_API_BASE=http://127.0.0.1:%API_PORT% && npm run dev -- --port %WEB_PORT% --strictPort"

timeout /t 3 /nobreak >nul
start "" "http://localhost:%WEB_PORT%"
echo.
echo Close the API and web windows to stop the development servers.
endlocal
