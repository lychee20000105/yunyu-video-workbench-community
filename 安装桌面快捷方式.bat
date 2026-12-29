@echo off
setlocal
cd /d "%~dp0"

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\create_desktop_shortcut.ps1"
if errorlevel 1 (
  echo.
  echo [ERROR] Failed to create desktop shortcut.
  pause
  exit /b 1
)

echo.
echo [DONE] Desktop shortcut created.
pause
