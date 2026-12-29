@echo off
setlocal
cd /d "%~dp0"

if exist "%~dp0YunyuShortvideoFactory.exe" (
  start "" "%~dp0YunyuShortvideoFactory.exe"
  exit /b 0
)

if exist "%~dp0dist\launcher\YunyuShortvideoFactory.exe" (
  start "" "%~dp0dist\launcher\YunyuShortvideoFactory.exe"
  exit /b 0
)

where uv >nul 2>nul
if errorlevel 1 (
  echo [ERROR] uv is not installed or not in PATH.
  echo Install uv first, or run: pip install uv
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  echo [INFO] Creating local Python environment...
  uv venv --python 3.12
)

echo [INFO] Installing or checking dependencies...
uv pip install -e .

echo [INFO] Starting Yunyu Shortvideo Factory...
start "" http://127.0.0.1:8877
.venv\Scripts\python.exe -m uvicorn yunyu_shortvideo_factory.app:app --host 127.0.0.1 --port 8877
pause
