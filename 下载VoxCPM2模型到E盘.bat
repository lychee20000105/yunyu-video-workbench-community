@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "YUNYU_MODEL_CACHE_ROOT=E:\AI\model-cache\yunyu-shortvideo-factory"
set "YUNYU_VOXCPM_MODEL_PATH=E:\AI\model-cache\yunyu-shortvideo-factory\voxcpm2"
set "HF_HOME=E:\AI\model-cache\yunyu-shortvideo-factory\huggingface"
set "HUGGINGFACE_HUB_CACHE=E:\AI\model-cache\yunyu-shortvideo-factory\huggingface\hub"
set "TRANSFORMERS_CACHE=E:\AI\model-cache\yunyu-shortvideo-factory\huggingface\transformers"
set "HF_ENDPOINT=https://hf-mirror.com"
set "HF_HUB_DISABLE_XET=1"
".venv\Scripts\python.exe" "scripts\download_voxcpm2_model.py"
pause
