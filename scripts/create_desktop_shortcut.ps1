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

$appName = -join ([char[]](0x4E91,0x5C7F,0x77ED,0x89C6,0x9891,0x5DE5,0x5382))
$desktop = [Environment]::GetFolderPath("Desktop")
$shortcutPath = Join-Path $desktop ($appName + ".lnk")

$shell = New-Object -ComObject WScript.Shell
$shortcutPaths = @($shortcutPath)
$shortcutRoots = @(
    (Join-Path ([Environment]::GetFolderPath("CommonStartMenu")) "Programs"),
    (Join-Path ([Environment]::GetFolderPath("StartMenu")) "Programs"),
    (Join-Path $env:APPDATA "Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar"),
    (Join-Path $env:APPDATA "Microsoft\Internet Explorer\Quick Launch\User Pinned\StartMenu")
) | Where-Object { $_ -and (Test-Path -LiteralPath $_) }

foreach ($shortcutRoot in $shortcutRoots) {
    $shortcutPaths += Get-ChildItem -LiteralPath $shortcutRoot -Recurse -Filter ($appName + ".lnk") -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty FullName
}

$updated = @()
foreach ($path in ($shortcutPaths | Sort-Object -Unique)) {
    try {
        $shortcut = $shell.CreateShortcut($path)
        $shortcut.TargetPath = $client
        $shortcut.Arguments = ""
        $shortcut.WorkingDirectory = Split-Path -Parent $client
        $shortcut.IconLocation = "$client,0"
        $shortcut.Description = "Start Yunyu Shortvideo Factory desktop client"
        $shortcut.Save()
        $updated += $path
    }
    catch {
        if ($path -eq $shortcutPath) { throw }
        if (-not $Quiet) { Write-Warning "Could not update shortcut: $path" }
    }
}

if (-not $Quiet) {
    $updated | ForEach-Object { Write-Host "[DONE] Shortcut updated: $_" }
    Write-Host "[INFO] Target: $client"
}
