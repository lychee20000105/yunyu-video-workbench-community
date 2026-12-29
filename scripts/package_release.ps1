$ErrorActionPreference = "Stop"

$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $root

$versionLine = Select-String -LiteralPath "pyproject.toml" -Pattern '^version\s*=\s*"([^"]+)"' | Select-Object -First 1
if (-not $versionLine) {
    throw "Cannot read version from pyproject.toml"
}
$version = $versionLine.Matches[0].Groups[1].Value
$packageName = "yunyu-shortvideo-factory-v$version"
$distDir = Join-Path $root "dist"
$stageDir = Join-Path $distDir $packageName
$zipPath = Join-Path $distDir "$packageName.zip"
$launcherBuildScript = Join-Path $root "scripts\build_launcher.ps1"
$launcherExe = Join-Path $distDir "launcher\YunyuShortvideoFactory.exe"
$launcherSource = Join-Path $root "scripts\launcher.py"

if (
    -not (Test-Path -LiteralPath $launcherExe) -or
    (Get-Item -LiteralPath $launcherSource).LastWriteTimeUtc -gt (Get-Item -LiteralPath $launcherExe).LastWriteTimeUtc
) {
    & $launcherBuildScript
}

New-Item -ItemType Directory -Force -Path $distDir | Out-Null
if (Test-Path $stageDir) {
    Remove-Item -LiteralPath $stageDir -Recurse -Force
}
if (Test-Path $zipPath) {
    Remove-Item -LiteralPath $zipPath -Force
}
New-Item -ItemType Directory -Force -Path $stageDir | Out-Null

$files = git -c core.quotePath=false ls-files --cached --others --exclude-standard
$blockedFiles = @()
foreach ($file in $files) {
    $normalized = $file -replace "\\", "/"
    $isEnvExample = $normalized -eq ".env.example"
    if (
        $normalized -match '^(data|output|tmp|dist|node_modules|\.venv|logs|secrets?)/' -or
        $normalized -match '^assets/(video_library|music_library)/.+' -or
        ((Split-Path -Leaf $normalized) -match '^\.env(\..*)?$' -and -not $isEnvExample) -or
        $normalized -match '\.(key|pem|p12|pfx|sqlite|db|log)$'
    ) {
        $blockedFiles += $file
    }
}
if ($blockedFiles.Count -gt 0) {
    throw "Package blocked because sensitive or generated files would be included:`n$($blockedFiles -join "`n")"
}
foreach ($file in $files) {
    $source = Join-Path $root $file
    $target = Join-Path $stageDir $file
    $targetParent = Split-Path -Parent $target
    New-Item -ItemType Directory -Force -Path $targetParent | Out-Null
    Copy-Item -LiteralPath $source -Destination $target -Force
}

if (-not (Test-Path $launcherExe)) {
    throw "Launcher exe was not created: $launcherExe"
}
Copy-Item -LiteralPath $launcherExe -Destination (Join-Path $stageDir "YunyuShortvideoFactory.exe") -Force

Compress-Archive -LiteralPath $stageDir -DestinationPath $zipPath -Force
$hash = Get-FileHash -LiteralPath $zipPath -Algorithm SHA256
$shaPath = "$zipPath.sha256"
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($shaPath, "$($hash.Hash)  $([System.IO.Path]::GetFileName($zipPath))`n", $utf8NoBom)
Write-Host "[DONE] Package created: $zipPath"
Write-Host "[DONE] SHA256: $shaPath"
