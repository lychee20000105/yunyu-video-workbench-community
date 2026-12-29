@echo off
setlocal
cd /d "%~dp0"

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

echo [INFO] Installing base dependencies...
uv pip install -e .

echo [INFO] Installing VoxCPM2 package. Model weights download on first clone run.
echo [INFO] This can take a long time and requires enough disk space and GPU memory.
uv pip install voxcpm soundfile

echo [INFO] Installing CUDA-enabled PyTorch for NVIDIA GPU.
echo [INFO] This download is about 2.6GB. Keep this window open.
uv pip install --force-reinstall torch torchaudio --index-url https://download.pytorch.org/whl/cu128

echo [INFO] Checking CUDA availability...
.venv\Scripts\python.exe -c "import torch; print('torch:', torch.__version__); print('cuda:', torch.cuda.is_available()); print('device:', torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'none')"

echo [DONE] VoxCPM2 package installed. Restart the app and choose VoxCPM2 in the UI.
pause
