@echo off
setlocal
cd /d "%~dp0"

if exist "%~dp0YunyuShortvideoFactory.exe" (
  start "" "%~dp0YunyuShortvideoFactory.exe" --lan
  exit /b 0
)

if exist "%~dp0dist\launcher\YunyuShortvideoFactory.exe" (
  start "" "%~dp0dist\launcher\YunyuShortvideoFactory.exe" --lan
  exit /b 0
)

where pythonw >nul 2>nul
if not errorlevel 1 (
  start "" pythonw "%~dp0scripts\launcher.py" --lan
  exit /b 0
)

where pyw >nul 2>nul
if not errorlevel 1 (
  start "" pyw "%~dp0scripts\launcher.py" --lan
  exit /b 0
)

where python >nul 2>nul
if errorlevel 1 (
  echo [ERROR] Python is not available.
  pause
  exit /b 1
)

start "" python "%~dp0scripts\launcher.py" --lan
