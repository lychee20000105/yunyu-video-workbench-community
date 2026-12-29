$ErrorActionPreference = "Stop"

$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$clientDir = Join-Path $root "dist\desktop-client\win-unpacked"
$client = Get-ChildItem -LiteralPath $clientDir -Filter "*.exe" -File |
    Where-Object { $_.Name -notin @("elevate.exe") } |
    Sort-Object LastWriteTime -Descending |
    Select-Object -First 1

if (-not $client) {
    throw "Desktop client executable not found under: $clientDir"
}

Remove-Item Env:ELECTRON_RUN_AS_NODE -ErrorAction SilentlyContinue
Start-Process -FilePath $client.FullName -WorkingDirectory $client.DirectoryName
