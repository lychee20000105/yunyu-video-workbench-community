$ErrorActionPreference = "Stop"

$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $root

function Write-Step($Message) {
    Write-Host "[DESKTOP] $Message"
}

function Invoke-Native($Command, [string[]]$Arguments) {
    & $Command @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Command failed: $Command $($Arguments -join ' ')"
    }
}

function Wait-FileStable($Path, [int]$Checks = 3, [int]$DelayMilliseconds = 800) {
    $lastLength = -1
    $stableCount = 0
    while ($stableCount -lt $Checks) {
        if (-not (Test-Path -LiteralPath $Path)) {
            throw "File was not created: $Path"
        }
        $item = Get-Item -LiteralPath $Path
        if ($item.Length -eq $lastLength) {
            $stableCount += 1
        }
        else {
            $lastLength = $item.Length
            $stableCount = 0
        }
        Start-Sleep -Milliseconds $DelayMilliseconds
    }
}

$node = Get-Command node -ErrorAction SilentlyContinue
if (-not $node) {
    throw "Node.js is not installed or not in PATH."
}

$npm = Get-Command npm.cmd -ErrorAction SilentlyContinue
if (-not $npm) {
    throw "npm is not installed or not in PATH."
}

$versionLine = Select-String -LiteralPath "pyproject.toml" -Pattern '^version\s*=\s*"([^"]+)"' | Select-Object -First 1
if (-not $versionLine) {
    throw "Cannot read version from pyproject.toml"
}
$version = $versionLine.Matches[0].Groups[1].Value

Write-Step "Project: $root"
Write-Step "Client version: v$version"

if (-not (Test-Path -LiteralPath "node_modules\electron")) {
    Write-Step "Installing desktop client dependencies..."
    $env:npm_config_omit = ""
    Invoke-Native $npm.Source @("install", "--include=dev")
}

Write-Step "Running JavaScript syntax checks..."
Invoke-Native "node" @("--check", "desktop-app\main.js")
Invoke-Native "node" @("--check", "desktop-app\preload.js")

Write-Step "Building Windows installer..."
Invoke-Native $npm.Source @("run", "desktop:pack")

$distDir = Join-Path $root "dist\desktop-client"
$installer = Get-ChildItem -LiteralPath $distDir -Filter "*.exe" -File -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -notlike "*.__uninstaller.exe" -and $_.Name -notlike "YunyuShortvideoFactory.exe" } |
    Sort-Object LastWriteTime -Descending |
    Select-Object -First 1
if (-not $installer) {
    throw "Desktop installer was not created under $distDir"
}

Wait-FileStable $installer.FullName
$hash = Get-FileHash -LiteralPath $installer.FullName -Algorithm SHA256
$productName = (-join ([char[]](0x4E91,0x5C7F,0x77ED,0x89C6,0x9891,0x5DE5,0x5382,0x684C,0x9762,0x7AEF)))
$manifest = [ordered]@{
    product = $productName
    version = $version
    filename = $installer.Name
    sha256 = $hash.Hash
    built_at = (Get-Date).ToString("s")
}
$manifestPath = Join-Path $distDir "desktop-client-manifest.json"
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($manifestPath, ($manifest | ConvertTo-Json), $utf8NoBom)

Write-Step "Installer: $($installer.FullName)"
Write-Step "SHA256: $($hash.Hash)"
Write-Step "Manifest: $manifestPath"
