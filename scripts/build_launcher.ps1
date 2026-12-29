$ErrorActionPreference = "Stop"

$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $root

$uvCache = [string]$env:UV_CACHE_DIR
$uvCacheDrive = if ($uvCache) { Split-Path -Qualifier $uvCache -ErrorAction SilentlyContinue } else { "" }
if (-not $uvCache -or ($uvCacheDrive -and -not (Test-Path -LiteralPath $uvCacheDrive))) {
    $env:UV_CACHE_DIR = Join-Path $env:TEMP "yunyu-shortvideo-factory-uv-cache"
}
New-Item -ItemType Directory -Force -Path $env:UV_CACHE_DIR | Out-Null

$uv = Get-Command uv -ErrorAction SilentlyContinue
if (-not $uv) {
    throw "uv was not found. Install uv before building the launcher."
}

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    & uv sync
    if ($LASTEXITCODE -ne 0) { throw "uv sync failed." }
}

$python = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    throw "Python venv was not found: $python"
}

& $python -c "import PyInstaller" 2>$null
if ($LASTEXITCODE -ne 0) {
    & uv pip install --offline --python $python "pyinstaller>=6.10"
    if ($LASTEXITCODE -ne 0) {
        & uv pip install --python $python "pyinstaller>=6.10"
        if ($LASTEXITCODE -ne 0) { throw "PyInstaller installation failed." }
    }
}

$distPath = Join-Path $root "dist\launcher"
$workPath = Join-Path $root "tmp\pyinstaller\build"
$specPath = Join-Path $root "tmp\pyinstaller"
New-Item -ItemType Directory -Force -Path $distPath, $workPath, $specPath | Out-Null

& $python -m PyInstaller `
    --onefile `
    --noconsole `
    --clean `
    --name "YunyuShortvideoFactory" `
    --distpath $distPath `
    --workpath $workPath `
    --specpath $specPath `
    "scripts\launcher.py"

$exe = Join-Path $distPath "YunyuShortvideoFactory.exe"
if (-not (Test-Path $exe)) {
    throw "Launcher build failed: $exe"
}

Write-Host "[DONE] Launcher created: $exe"
