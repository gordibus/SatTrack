# Lance la web app SatRX : backend FastAPI (:8000) et frontend Vite (:5173), chacun dans sa console.
# Usage, depuis n'importe ou :  powershell -ExecutionPolicy Bypass -File webapp\start.ps1
$root = Split-Path -Parent $PSScriptRoot
$py = Join-Path $root ".venv\Scripts\python.exe"
Start-Process powershell -WorkingDirectory $root -ArgumentList "-NoExit", "-Command", "& '$py' -m uvicorn main:app --app-dir webapp/backend --host 127.0.0.1 --port 8000"
Start-Process powershell -WorkingDirectory (Join-Path $PSScriptRoot "frontend") -ArgumentList "-NoExit", "-Command", "npm run dev -- --host 127.0.0.1 --port 5173"
Start-Sleep -Seconds 3
Start-Process "http://127.0.0.1:5173/"
