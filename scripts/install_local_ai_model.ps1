$ErrorActionPreference = "Stop"

$model = "qwen2.5:3b"

Write-Host "[INFO] Checking Ollama..."
$ollamaPath = $null
$ollama = Get-Command ollama -ErrorAction SilentlyContinue
if ($ollama) {
    $ollamaPath = $ollama.Source
}
if (-not $ollama) {
    Write-Host "[INFO] Ollama not found. Installing with winget..."
    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if (-not $winget) {
        throw "winget is not available. Install Ollama from https://ollama.com/download/windows"
    }
    & $winget.Source install --id Ollama.Ollama -e --accept-package-agreements --accept-source-agreements
    $ollama = Get-Command ollama -ErrorAction SilentlyContinue
    if (-not $ollama) {
        $defaultPath = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe"
        if (Test-Path $defaultPath) {
            $ollamaPath = $defaultPath
        }
    }
}

if (-not $ollamaPath) {
    throw "Ollama install finished but ollama.exe was not found. Restart Windows or add Ollama to PATH, then rerun this script."
}

Write-Host "[INFO] Starting Ollama service if needed..."
$apiOk = $false
try {
    Invoke-RestMethod -Uri "http://127.0.0.1:11434/api/version" -TimeoutSec 3 | Out-Null
    $apiOk = $true
} catch {
    $apiOk = $false
}

if (-not $apiOk) {
    Start-Process -FilePath $ollamaPath -ArgumentList "serve" -WindowStyle Hidden
    Start-Sleep -Seconds 5
}

Write-Host "[INFO] Pulling local classification model: $model"
& $ollamaPath pull $model

Write-Host "[INFO] Verifying model list..."
$tags = Invoke-RestMethod -Uri "http://127.0.0.1:11434/api/tags" -TimeoutSec 15
$names = @($tags.models | ForEach-Object { $_.name })
if ($names -notcontains $model) {
    throw "Model $model was not found after pull."
}

Write-Host "[DONE] Local AI classification model is ready: $model"
