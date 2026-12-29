param(
    [int]$Port = 8877,
    [string]$ConfigPath = "",
    [switch]$PrepareOnly,
    [switch]$ResetCredentials,
    [string]$AdminPasswordForSetup = "",
    [switch]$RequireLogin,
    [switch]$NoLogin,
    [switch]$ShowLanPassword
)

$ErrorActionPreference = "Stop"

function Write-Step($Message) {
    Write-Host "[LAN] $Message"
}

function New-RandomToken([int]$ByteCount = 48) {
    $bytes = New-Object byte[] $ByteCount
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        $rng.GetBytes($bytes)
    }
    finally {
        $rng.Dispose()
    }
    return [Convert]::ToBase64String($bytes).TrimEnd("=").Replace("+", "-").Replace("/", "_")
}

function New-LanPassword {
    return "Yunyu-" + (New-RandomToken 18).Replace("_", "A").Replace("-", "B")
}

function Convert-SecureStringToPlainText($SecureValue) {
    $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($SecureValue)
    try {
        return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr)
    }
    finally {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr)
    }
}

function Get-LanIPv4Addresses {
    $addresses = @()
    try {
        $addresses = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction Stop |
            Where-Object {
                $_.IPAddress -and
                $_.IPAddress -notlike "127.*" -and
                $_.IPAddress -notlike "169.254.*" -and
                $_.IPAddress -notlike "0.*" -and
                $_.IPAddress -notlike "255.*"
            } |
            Sort-Object InterfaceMetric, InterfaceIndex |
            Select-Object -ExpandProperty IPAddress -Unique
    }
    catch {
        $addresses = @()
    }
    if (-not $addresses -or $addresses.Count -eq 0) {
        $addresses = ipconfig |
            Select-String -Pattern "IPv4" |
            ForEach-Object {
                if ($_.Line -match "(\d{1,3}(?:\.\d{1,3}){3})") { $matches[1] }
            } |
            Where-Object { $_ -notlike "127.*" -and $_ -notlike "169.254.*" } |
            Select-Object -Unique
    }
    return @($addresses)
}

function Test-AppEndpoint($Url) {
    try {
        $response = Invoke-RestMethod -Uri $Url -TimeoutSec 2
        return $response
    }
    catch {
        return $null
    }
}

function Protect-LanSecret($Value) {
    Add-Type -AssemblyName System.Security
    $bytes = [Text.Encoding]::UTF8.GetBytes([string]$Value)
    $protected = [System.Security.Cryptography.ProtectedData]::Protect(
        $bytes,
        $null,
        [System.Security.Cryptography.DataProtectionScope]::CurrentUser
    )
    return [Convert]::ToBase64String($protected)
}

function Unprotect-LanSecret($Value) {
    if (-not $Value) { return "" }
    try {
        Add-Type -AssemblyName System.Security
        $bytes = [Convert]::FromBase64String([string]$Value)
        $plain = [System.Security.Cryptography.ProtectedData]::Unprotect(
            $bytes,
            $null,
            [System.Security.Cryptography.DataProtectionScope]::CurrentUser
        )
        return [Text.Encoding]::UTF8.GetString($plain)
    }
    catch {
        return ""
    }
}

function Test-TcpPortOpen([int]$CheckPort) {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $client.Connect("127.0.0.1", $CheckPort)
        return $true
    }
    catch {
        return $false
    }
    finally {
        $client.Close()
    }
}

function Test-YunyuServicePort([int]$CheckPort) {
    $version = Test-AppEndpoint "http://127.0.0.1:$CheckPort/api/version"
    if ($version -and ($null -ne $version.running_version -or $null -ne $version.disk_version)) {
        return $true
    }
    $status = Test-AppEndpoint "http://127.0.0.1:$CheckPort/api/auth/status"
    if ($status -and ($null -ne $status.public_mode) -and ($null -ne $status.authenticated)) {
        return $true
    }
    return $false
}

function Resolve-StartupPort([int]$PreferredPort) {
    if (Test-YunyuServicePort $PreferredPort) {
        return $PreferredPort
    }
    if (-not (Test-TcpPortOpen $PreferredPort)) {
        return $PreferredPort
    }
    Write-Step "Port $PreferredPort is occupied by another service. Searching for a free port..."
    $maxPort = [Math]::Min(65535, $PreferredPort + 80)
    for ($candidate = $PreferredPort + 1; $candidate -le $maxPort; $candidate++) {
        if (-not (Test-TcpPortOpen $candidate)) {
            Write-Step "Using free port $candidate."
            return $candidate
        }
    }
    throw "Ports $PreferredPort-$maxPort are occupied. Close other services and try again."
}

function Test-AdminPasswordShape($Password, $Username) {
    if ([string]::IsNullOrWhiteSpace($Password) -or $Password.Length -lt 12) {
        throw "Admin password must be at least 12 characters."
    }
    $lower = $Password.ToLowerInvariant()
    if ($lower -eq $Username.ToLowerInvariant() -or $lower.Contains($Username.ToLowerInvariant())) {
        throw "Admin password cannot contain the username."
    }
    if (($lower.ToCharArray() | Select-Object -Unique).Count -le 2) {
        throw "Admin password cannot be made from repeated characters."
    }
}

function Read-AdminPassword($Username) {
    if ($AdminPasswordForSetup) {
        Test-AdminPasswordShape $AdminPasswordForSetup $Username
        return $AdminPasswordForSetup
    }
    while ($true) {
        Write-Host ""
        Write-Host "First LAN startup needs an admin password."
        Write-Host "Use at least 12 characters. Keep it private."
        $first = Convert-SecureStringToPlainText (Read-Host "Admin password" -AsSecureString)
        $second = Convert-SecureStringToPlainText (Read-Host "Repeat password" -AsSecureString)
        if ($first -ne $second) {
            Write-Host "[WARN] Passwords do not match."
            continue
        }
        try {
            Test-AdminPasswordShape $first $Username
            return $first
        }
        catch {
            Write-Host "[WARN] $($_.Exception.Message)"
        }
    }
}

function Read-LanConfig($Path) {
    if (-not (Test-Path -LiteralPath $Path)) {
        return @{}
    }
    try {
        $raw = Get-Content -LiteralPath $Path -Raw -Encoding UTF8
        if (-not $raw.Trim()) {
            return @{}
        }
        $object = $raw | ConvertFrom-Json
        $table = @{}
        foreach ($property in $object.PSObject.Properties) {
            $table[$property.Name] = [string]$property.Value
        }
        return $table
    }
    catch {
        Write-Host "[WARN] Cannot read LAN config. It will be recreated."
        return @{}
    }
}

function Save-LanConfig($Path, $Config) {
    $parent = Split-Path -Parent $Path
    New-Item -ItemType Directory -Force -Path $parent | Out-Null
    $encryptedPassword = if ($Config["admin_password_encrypted"]) { [string]$Config["admin_password_encrypted"] } else { Protect-LanSecret $Config["admin_password"] }
    $encryptedSessionSecret = if ($Config["session_secret_encrypted"]) { [string]$Config["session_secret_encrypted"] } else { Protect-LanSecret $Config["session_secret"] }
    if (-not $encryptedPassword -or -not $encryptedSessionSecret) {
        throw "Windows DPAPI could not protect LAN credentials."
    }
    $payload = [ordered]@{
        admin_username = $Config["admin_username"]
        admin_password_encrypted = $encryptedPassword
        session_secret_encrypted = $encryptedSessionSecret
        created_for = "LAN-only startup on this computer"
        updated_at = (Get-Date).ToString("s")
    }
    $json = $payload | ConvertTo-Json
    [System.IO.File]::WriteAllText($Path, $json, [System.Text.Encoding]::UTF8)
}

function Save-LanLoginNote($Root, $Port, $Username, $ConfigPath) {
    $noteParent = Split-Path -Parent $ConfigPath
    if (-not $noteParent) { $noteParent = Join-Path $Root "data" }
    $notePath = Join-Path $noteParent "lan_admin_login.txt"
    $lines = @(
        "Yunyu Shortvideo Factory LAN admin login",
        "",
        "This file stays only on this computer under data/. It is excluded from Git and release packages.",
        "Local URL: http://127.0.0.1:$Port",
        "Username: $Username",
        "Password: Protected by Windows DPAPI; it is intentionally not written to this file.",
        "To display it on this computer only, rerun this script with -ShowLanPassword.",
        "",
        "After login, open Configuration Center -> User Management to create user accounts or reset passwords.",
        "Config file: $ConfigPath"
    )
    [System.IO.File]::WriteAllText($notePath, ($lines -join [Environment]::NewLine), [System.Text.Encoding]::UTF8)
    return $notePath
}

$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $root

Write-Step "Project: $root"

if ($ShowLanPassword) {
    if (-not $ConfigPath) {
        $ConfigPath = Join-Path $root "data\lan_startup.env.json"
    }
    $stored = Read-LanConfig $ConfigPath
    $shownPassword = Unprotect-LanSecret $stored['admin_password_encrypted']
    if (-not $shownPassword) {
        $shownPassword = [string]$stored['admin_password']
    }
    if (-not $shownPassword) {
        throw "LAN administrator password cannot be decrypted by the current Windows user."
    }
    $shownUsername = if ($stored['admin_username']) { $stored['admin_username'] } else { "admin" }
    Write-Host "Username: $shownUsername"
    Write-Host "Password: $shownPassword"
    exit 0
}

$uvCache = [string]$env:UV_CACHE_DIR
$uvCacheDrive = if ($uvCache) { Split-Path -Qualifier $uvCache -ErrorAction SilentlyContinue } else { "" }
if (-not $uvCache -or ($uvCacheDrive -and -not (Test-Path -LiteralPath $uvCacheDrive))) {
    $env:UV_CACHE_DIR = Join-Path $env:TEMP "yunyu-shortvideo-factory-uv-cache"
}
New-Item -ItemType Directory -Force -Path $env:UV_CACHE_DIR | Out-Null

$uv = Get-Command uv -ErrorAction SilentlyContinue
if (-not $uv) {
    throw "uv is not installed or not in PATH. Install uv first, or run: pip install uv"
}

$python = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $python)) {
    Write-Step "Creating Python environment..."
    & uv venv --python 3.12
    if ($LASTEXITCODE -ne 0) { throw "uv venv failed." }
}

if (-not (Test-Path -LiteralPath $python)) {
    throw "Python environment was not created: $python"
}

$importCheck = & $python -c "import yunyu_shortvideo_factory" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Step "Installing project dependencies..."
    & uv pip install -e .
    if ($LASTEXITCODE -ne 0) { throw "Project dependency installation failed." }
}

$lanIps = Get-LanIPv4Addresses
$requestedPort = $Port
$Port = Resolve-StartupPort $Port
if ($Port -ne $requestedPort) {
    Write-Step "Requested port $requestedPort is unavailable; switched to http://127.0.0.1:$Port"
}

$env:PYTHONUTF8 = "1"
function Test-CachePathAnchor {
    param([string]$PathValue)
    if (-not $PathValue) { return $false }
    try {
        $qualifier = Split-Path -Qualifier $PathValue
        return (-not $qualifier) -or (Test-Path -LiteralPath $qualifier)
    } catch {
        return $false
    }
}

function Set-CacheEnvironmentPath {
    param([string]$Name, [string]$DefaultValue)
    $current = [Environment]::GetEnvironmentVariable($Name, "Process")
    if (-not $current -or -not (Test-CachePathAnchor $current)) {
        [Environment]::SetEnvironmentVariable($Name, $DefaultValue, "Process")
    }
}

$fallbackModelCacheRoot = if (Test-Path -LiteralPath "E:\") { "E:\AI\model-cache\yunyu-shortvideo-factory" } else { Join-Path $root "model_cache" }
$modelCacheRoot = if ($env:YUNYU_MODEL_CACHE_ROOT -and (Test-CachePathAnchor $env:YUNYU_MODEL_CACHE_ROOT)) { $env:YUNYU_MODEL_CACHE_ROOT } else { $fallbackModelCacheRoot }
$env:YUNYU_MODEL_CACHE_ROOT = $modelCacheRoot
Set-CacheEnvironmentPath "HF_HOME" (Join-Path $modelCacheRoot "huggingface")
Set-CacheEnvironmentPath "HUGGINGFACE_HUB_CACHE" (Join-Path $modelCacheRoot "huggingface\hub")
Set-CacheEnvironmentPath "TRANSFORMERS_CACHE" (Join-Path $modelCacheRoot "huggingface\transformers")
Set-CacheEnvironmentPath "MODELSCOPE_CACHE" (Join-Path $modelCacheRoot "modelscope")
Set-CacheEnvironmentPath "MODELSCOPE_CACHE_DIR" (Join-Path $modelCacheRoot "modelscope")
Set-CacheEnvironmentPath "TORCH_HOME" (Join-Path $modelCacheRoot "torch")
Set-CacheEnvironmentPath "XDG_CACHE_HOME" (Join-Path $modelCacheRoot "xdg")
Set-CacheEnvironmentPath "WHISPER_CACHE_DIR" (Join-Path $modelCacheRoot "whisper")
if (-not $env:HF_ENDPOINT) { $env:HF_ENDPOINT = "https://hf-mirror.com" }
if (-not $env:HF_HUB_DISABLE_XET) { $env:HF_HUB_DISABLE_XET = "1" }
@($env:HF_HOME, $env:HUGGINGFACE_HUB_CACHE, $env:TRANSFORMERS_CACHE, $env:MODELSCOPE_CACHE, $env:TORCH_HOME, $env:XDG_CACHE_HOME, $env:WHISPER_CACHE_DIR) | ForEach-Object {
    New-Item -ItemType Directory -Force -Path $_ | Out-Null
}
$shareName = (-join ([char[]](0x0068,0x76D8,0xFF08,0x8FD0,0x8425,0xFF09)))
$libraryName = (-join ([char[]](0x4E91,0x5C7F,0x77ED,0x89C6,0x9891,0x5DE5,0x5382,0x8D44,0x6599,0x5E93)))
$requestedLibraryRoot = if ($env:YUNYU_LIBRARY_ROOT) { $env:YUNYU_LIBRARY_ROOT } else { "\\192.168.1.100\$shareName\$libraryName" }
try {
    if (Test-Path -LiteralPath $requestedLibraryRoot) {
        if (-not (Test-Path -LiteralPath $requestedLibraryRoot -PathType Container)) {
            throw "Library root exists but is not a directory."
        }
    }
    else {
        New-Item -ItemType Directory -Force -Path $requestedLibraryRoot -ErrorAction Stop | Out-Null
    }
    @("\u7d20\u6750\u5e93", "\u97f3\u4e50\u5e93", "\u751f\u6210\u8bb0\u5f55\u548c\u8bd5\u542c", "\u6210\u7247\u5e93") | ForEach-Object {
        $libraryChild = Join-Path $requestedLibraryRoot $_
        New-Item -ItemType Directory -Force -Path $libraryChild -ErrorAction Stop | Out-Null
        if (-not (Test-Path -LiteralPath $libraryChild -PathType Container)) {
            throw "Library child path is not writable: $libraryChild"
        }
    }
    $env:YUNYU_LIBRARY_ROOT = $requestedLibraryRoot
}
catch {
    $env:YUNYU_LIBRARY_ROOT = $root
    Write-Warning "Shared library is unavailable. Using the local project library for this run."
}
if (-not $NoLogin) {
    if (-not $ConfigPath) {
        $ConfigPath = Join-Path $root "data\lan_startup.env.json"
    }
    Write-Step "Login config: $ConfigPath"
    $config = Read-LanConfig $ConfigPath
    $username = if ($env:YUNYU_ADMIN_USERNAME) { $env:YUNYU_ADMIN_USERNAME } elseif ($config["admin_username"]) { $config["admin_username"] } else { "admin" }
    $passwordFromEnv = [string]$env:YUNYU_ADMIN_PASSWORD
    $storedPassword = if ($config["admin_password_encrypted"]) { Unprotect-LanSecret $config["admin_password_encrypted"] } else { [string]$config["admin_password"] }
    if ($config["admin_password_encrypted"] -and -not $storedPassword -and -not $passwordFromEnv -and -not $ResetCredentials) {
        throw "LAN administrator password cannot be decrypted by the current Windows user. Use the Windows account that created this configuration."
    }
    $password = if ($passwordFromEnv) { $passwordFromEnv } elseif ($storedPassword -and -not $ResetCredentials) { $storedPassword } elseif ($AdminPasswordForSetup) { Read-AdminPassword $username } else { New-LanPassword }
    $storedSessionSecret = if ($config["session_secret_encrypted"]) { Unprotect-LanSecret $config["session_secret_encrypted"] } elseif ($config["session_secret"]) { [string]$config["session_secret"] } else { "" }
    if ($config["session_secret_encrypted"] -and -not $storedSessionSecret -and -not $ResetCredentials) {
        throw "LAN session secret cannot be decrypted by the current Windows user. Use the Windows account that created this configuration."
    }
    $sessionSecret = if ($storedSessionSecret -and -not $ResetCredentials) { $storedSessionSecret } else { New-RandomToken 48 }

    if (-not $config["admin_password_encrypted"]) {
        $config["admin_password"] = $password
    }
    if (-not $config["session_secret_encrypted"]) {
        $config["session_secret"] = $sessionSecret
    }

    Test-AdminPasswordShape $password $username

    if (-not $passwordFromEnv) {
        $config["admin_username"] = $username
        $config["admin_password"] = $password
        $config.Remove("admin_password_encrypted")
        $config["session_secret"] = $sessionSecret
        Save-LanConfig $ConfigPath $config
        Write-Step "Credentials saved locally under data/. Do not commit or share this file."
    }
    else {
        Write-Step "Using admin password from current environment."
    }
    $loginNotePath = Save-LanLoginNote $root $Port $username $ConfigPath

    $trusted = @("127.0.0.1", "localhost")
    if ($env:COMPUTERNAME) {
        $trusted += $env:COMPUTERNAME
    }
    $trusted += $lanIps
    $trusted = $trusted | Where-Object { $_ } | Select-Object -Unique

    $env:YUNYU_PUBLIC_MODE = "1"
    $env:YUNYU_ENABLE_DOCS = "0"
    $env:YUNYU_TRUST_PROXY_HEADERS = "0"
    $env:YUNYU_SESSION_COOKIE_SECURE = "0"
    $env:YUNYU_ADMIN_USERNAME = $username
    $env:YUNYU_ADMIN_PASSWORD = $password
    $env:YUNYU_SESSION_SECRET = $sessionSecret
    $env:YUNYU_TRUSTED_HOSTS = ($trusted -join ",")
    $env:YUNYU_ALLOW_LOCAL_SERVER_OPEN = "1"
}
else {
    $env:YUNYU_PUBLIC_MODE = "0"
    $env:YUNYU_ENABLE_DOCS = "1"
    $env:YUNYU_ALLOW_INSECURE_REMOTE = "1"
    Remove-Item Env:\YUNYU_ADMIN_PASSWORD -ErrorAction SilentlyContinue
    Remove-Item Env:\YUNYU_SESSION_SECRET -ErrorAction SilentlyContinue
    Remove-Item Env:\YUNYU_TRUSTED_HOSTS -ErrorAction SilentlyContinue
    Remove-Item Env:\YUNYU_ALLOW_LOCAL_SERVER_OPEN -ErrorAction SilentlyContinue
}

Write-Host ""
Write-Step "Local URL: http://127.0.0.1:$Port"
foreach ($ip in $lanIps) {
    Write-Step "LAN URL:   http://$ip`:$Port"
}
if (-not $lanIps -or $lanIps.Count -eq 0) {
    Write-Host "[WARN] No LAN IPv4 address was detected. Check Wi-Fi/Ethernet connection."
}
if (-not $NoLogin) {
    Write-Host "[INFO] Login username: $username"
    Write-Host "[INFO] Admin password is saved locally: $loginNotePath"
}
else {
    Write-Host "[INFO] No login is required in LAN mode. Only use this on a trusted local network."
}
Write-Host "[INFO] If Windows Firewall asks, allow Python on Private networks."
Write-Host "[INFO] Library root: $env:YUNYU_LIBRARY_ROOT"

if ($PrepareOnly) {
    Write-Step "PrepareOnly finished."
    exit 0
}

$status = Test-AppEndpoint "http://127.0.0.1:$Port/api/auth/status"
if ($status) {
    if ((-not $NoLogin) -and ($status.public_mode -ne $true)) {
        throw "A no-login LAN server is already running on this port. Close the old service or start with the desktop launcher so it can restart after current jobs finish."
    }
    Write-Step "A server is already running on this port."
    Start-Process "http://127.0.0.1:$Port"
    exit 0
}

Start-Process "http://127.0.0.1:$Port"
Write-Step "Starting FastAPI on 0.0.0.0:$Port ..."
& $python -m uvicorn yunyu_shortvideo_factory.app:app --host 0.0.0.0 --port $Port --workers 1 --no-proxy-headers
