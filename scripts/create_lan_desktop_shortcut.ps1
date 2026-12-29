param(
    [switch]$Quiet,
    [switch]$SkipBuild
)

$ErrorActionPreference = "Stop"

$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $root

$clientCandidates = @(
    (Join-Path $root "dist\desktop-client\win-unpacked\YunyuShortvideoFactory.exe"),
    (Join-Path $root "YunyuShortvideoFactory.exe")
)

$client = $clientCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $client -and -not $SkipBuild) {
    & (Join-Path $root "scripts\build_desktop_client.ps1")
    $client = $clientCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
}

if (-not $client) {
    throw "Desktop client exe was not found. Run scripts\build_desktop_client.ps1 first."
}

$desktop = [Environment]::GetFolderPath("Desktop")
$shortcutName = -join ([char[]](0x4E91,0x5C7F,0x77ED,0x89C6,0x9891,0x5DE5,0x5382,0x002D,0x5C40,0x57DF,0x7F51))
$shortcutPath = Join-Path $desktop ($shortcutName + ".lnk")

$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath = $client
$shortcut.Arguments = ""
$shortcut.WorkingDirectory = Split-Path -Parent $client
$shortcut.IconLocation = "$client,0"
$shortcut.Description = "Start Yunyu Shortvideo Factory desktop client on LAN"
$shortcut.Save()

if (-not $Quiet) {
    Write-Host "[DONE] LAN desktop shortcut created: $shortcutPath"
    Write-Host "[INFO] Target: $client"
}
