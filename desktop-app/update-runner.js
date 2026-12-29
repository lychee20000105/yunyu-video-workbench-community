const fs = require("fs");
const path = require("path");
const crypto = require("crypto");
const { spawn } = require("child_process");

function psLiteral(value) { return "'" + String(value).replace(/'/g, "''") + "'"; }
function readUpdateState(cacheDir) {
  try { const value = JSON.parse(fs.readFileSync(path.join(cacheDir, "update-state.json"), "utf8").replace(/^\uFEFF/, "")); return value && typeof value === "object" ? value : null; }
  catch { return null; }
}
function saveUpdateState(cacheDir, state) {
  fs.mkdirSync(cacheDir, { recursive: true });
  const target = path.join(cacheDir, "update-state.json");
  const temporary = target + "." + process.pid + ".tmp";
  fs.writeFileSync(temporary, JSON.stringify(state, null, 2), "utf8");
  fs.renameSync(temporary, target);
}
function writeUpdateRunner({ cacheDir, installerPath, installDir, exePath, targetVersion, currentPid = process.pid }) {
  if (!/^\d+\.\d+\.\d+$/.test(targetVersion)) throw new Error("更新版本号无效。");
  if (![cacheDir, installerPath, installDir, exePath].every(value => typeof value === "string" && path.isAbsolute(value) && !/[\r\n\0]/.test(value))) throw new Error("更新路径无效。");
  if (!Number.isSafeInteger(currentPid) || currentPid < 1) throw new Error("客户端进程无效。");
  const id = crypto.randomUUID();
  const readyPath = path.join(cacheDir, "runner-" + id + ".ready");
  const runnerPath = path.join(cacheDir, "runner-" + id + ".ps1");
  const statePath = path.join(cacheDir, "update-state.json");
  const logPath = path.join(cacheDir, "update-runner.log");
  const script = [
    "$ErrorActionPreference = 'Stop'", "$ProgressPreference = 'SilentlyContinue'",
    "$currentPid = " + currentPid,
    "$installer = " + psLiteral(installerPath), "$installDir = " + psLiteral(installDir), "$exe = " + psLiteral(exePath),
    "$targetVersion = " + psLiteral(targetVersion), "$statePath = " + psLiteral(statePath), "$readyPath = " + psLiteral(readyPath), "$logPath = " + psLiteral(logPath),
    "$phase = 'preparing'", "$utf8 = New-Object System.Text.UTF8Encoding($false)",
    "function Save-State([string]$status, [string]$message) {",
    "  $state = @{ status=$status; phase=$script:phase; targetVersion=$targetVersion; message=$message; updatedAt=[DateTime]::UtcNow.ToString('o') }",
    "  $temporary = $statePath + '.' + $PID + '.tmp'",
    "  [IO.File]::WriteAllText($temporary, ($state | ConvertTo-Json -Compress), $utf8)",
    "  Move-Item -LiteralPath $temporary -Destination $statePath -Force",
    "  [IO.File]::AppendAllText($logPath, ([DateTime]::UtcNow.ToString('o') + ' ' + $status + ' ' + $script:phase + ' ' + $message + [Environment]::NewLine), $utf8)",
    "}",
    "try {",
    "  if (!(Test-Path -LiteralPath $installer -PathType Leaf)) { throw 'The downloaded installer is missing.' }",
    "  if (!(Test-Path -LiteralPath $exe -PathType Leaf)) { throw 'The installed client executable is missing.' }",
    "  Save-State 'running' 'Update helper started.'",
    "  [IO.File]::WriteAllText($readyPath, 'ready', $utf8)",
    "  $phase = 'waiting-for-client'",
    "  $oldClient = Get-Process -Id $currentPid -ErrorAction SilentlyContinue",
    "  if ($oldClient -and !$oldClient.WaitForExit(120000)) { throw 'The old client did not exit in time.' }",
    "  $phase = 'installing'", "  Save-State 'running' 'Installing the verified package.'",
    "  $psi = New-Object System.Diagnostics.ProcessStartInfo",
    "  $psi.FileName = $installer", "  $psi.UseShellExecute = $true", "  $psi.WindowStyle = [System.Diagnostics.ProcessWindowStyle]::Hidden",
    // NSIS requires /D= to be the last argument, without quotes, even for spaces.
    "  $psi.Arguments = '/S --updated /D=' + $installDir",
    "  $setup = [System.Diagnostics.Process]::Start($psi)",
    "  if (!$setup.WaitForExit(300000)) { throw 'The installer did not finish within five minutes.' }",
    "  if ($setup.ExitCode -ne 0) { throw ('Installer exit code: ' + $setup.ExitCode) }",
    "  $phase = 'verifying-version'",
    "  if (!(Test-Path -LiteralPath $exe -PathType Leaf)) { throw 'The updated executable was not found.' }",
    "  $actualVersion = [Diagnostics.FileVersionInfo]::GetVersionInfo($exe).ProductVersion",
    "  if (($actualVersion -replace '^([0-9]+\\.[0-9]+\\.[0-9]+).*$', '$1') -ne $targetVersion) { throw ('Installed version mismatch: ' + $actualVersion) }",
    "  $phase = 'restarting'", "  Save-State 'installed' 'Installation verified; reopening the client.'",
    "  Start-Process -FilePath $exe -WorkingDirectory $installDir -ArgumentList '--updated' | Out-Null",
    "} catch {",
    "  Save-State 'failed' $_.Exception.Message",
    "  $oldClient = Get-Process -Id $currentPid -ErrorAction SilentlyContinue",
    "  if (!$oldClient -and (Test-Path -LiteralPath $exe -PathType Leaf)) { Start-Process -FilePath $exe -WorkingDirectory $installDir -ArgumentList '--update-recovery' | Out-Null }",
    "  exit 1",
    "}", "",
  ].join("\r\n");
  fs.mkdirSync(cacheDir, { recursive: true });
  // Windows PowerShell 5.1 needs the BOM to read Chinese paths as UTF-8.
  fs.writeFileSync(runnerPath, "\uFEFF" + script, "utf8");
  return { runnerPath, readyPath, statePath, logPath };
}
async function startUpdateRunner(options) {
  const runner = writeUpdateRunner(options);
  const powershell = path.join(process.env.SystemRoot || "C:\\Windows", "System32", "WindowsPowerShell", "v1.0", "powershell.exe");
  const logDescriptor = fs.openSync(path.join(options.cacheDir, "update-helper-output.log"), "a");
  // Start-Process gives the worker its own Windows console lifetime. A direct
  // detached PowerShell 5.1 process can exit before executing the script.
  const workerArgs = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' + runner.runnerPath + '"';
  const bootstrap = "$ProgressPreference = 'SilentlyContinue'; Start-Process -FilePath " + psLiteral(powershell) + " -WindowStyle Hidden -ArgumentList " + psLiteral(workerArgs);
  let child;
  try { child = spawn(powershell, ["-NoProfile", "-NonInteractive", "-EncodedCommand", Buffer.from(bootstrap, "utf16le").toString("base64")], { stdio: ["ignore", logDescriptor, logDescriptor], windowsHide: true }); }
  finally { fs.closeSync(logDescriptor); }
  let launchError; let exitCode;
  child.on("error", error => { launchError = error; }); child.on("exit", code => { exitCode = code; });
  for (let i = 0; i < 120; i++) {
    if (launchError) throw new Error("更新程序无法启动：" + launchError.message);
    if (fs.existsSync(runner.readyPath)) { child.unref(); return runner; }
    if (typeof exitCode === "number" && exitCode !== 0) break;
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  child.unref();
  throw new Error("更新程序未能准备就绪，客户端将保持打开。请重试或下载完整安装包。");
}
module.exports = { readUpdateState, saveUpdateState, writeUpdateRunner, startUpdateRunner };
