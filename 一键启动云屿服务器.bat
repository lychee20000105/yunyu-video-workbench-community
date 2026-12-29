@echo off
setlocal
cd /d "%~dp0"

set "ARGS=--lan --server-only"

if exist "%~dp0YunyuShortvideoFactory.exe" (
  start "" "%~dp0YunyuShortvideoFactory.exe" %ARGS%
  exit /b 0
)

if exist "%~dp0dist\launcher\YunyuShortvideoFactory.exe" (
  start "" "%~dp0dist\launcher\YunyuShortvideoFactory.exe" %ARGS%
  exit /b 0
)

where pythonw >nul 2>nul
if not errorlevel 1 (
  start "" pythonw "%~dp0scripts\launcher.py" %ARGS%
  exit /b 0
)

where pyw >nul 2>nul
if not errorlevel 1 (
  start "" pyw "%~dp0scripts\launcher.py" %ARGS%
  exit /b 0
)

where powershell >nul 2>nul
if not errorlevel 1 (
  start "" powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -Command "Start-Process -FilePath 'python' -ArgumentList @('%~dp0scripts\launcher.py','--lan','--server-only') -WindowStyle Hidden"
  exit /b 0
)

echo [ERROR] Python is not available. Please install Python or build the launcher first.
pause
