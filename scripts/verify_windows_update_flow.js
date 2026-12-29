const fs = require("fs");
const path = require("path");
const http = require("http");
const assert = require("assert/strict");
const crypto = require("crypto");
const { spawn, execFileSync } = require("child_process");
const { _electron: electron, chromium } = require("playwright");
const { startUpdateRunner, readUpdateState } = require("../desktop-app/update-runner");
const ROOT = path.resolve(__dirname, "..");
const fixture = JSON.parse(fs.readFileSync(path.join(ROOT, "tmp/active-update-verification.json"), "utf8"));
const BASE = "http://127.0.0.1:" + fixture.port;
const install = path.join(fixture.root, "中文 空格 安装目录");
const profile = path.join(fixture.root, "独立 登录 配置");
console.log("Fixture paths loaded", install);
const exe = path.join(install, fixture.exeName + ".exe");
const cache = path.join(profile, "updates");
const installer = path.join(fixture.root, "output-" + fixture.newVersion, "UpdaterVerification-Setup-" + fixture.newVersion + ".exe");
const targetVersion = fixture.newVersion;
const output = path.join(ROOT, "output/playwright/updater-" + Date.now());
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
const env = { ...process.env, YUNYU_SERVER_URL: BASE, YUNYU_ALLOW_LOCAL_SERVER_START: "1", YUNYU_ELECTRON_TEST: "1", YUNYU_ELECTRON_TEST_USER_DATA: profile, YUNYU_TEST_UPDATE_INTERVAL_MS: "1000" };
delete env.ELECTRON_RUN_AS_NODE;
let offeredVersion = fixture.oldVersion;
let app; let browser;
function versionOf(filename) {
  return execFileSync("powershell.exe", ["-NoProfile", "-Command", "[Diagnostics.FileVersionInfo]::GetVersionInfo('" + filename.replace(/'/g, "''") + "').ProductVersion"], { encoding: "utf8", windowsHide: true }).trim().split(".").slice(0,3).join(".");
}
async function until(fn, timeout = 90000) { const start = Date.now(); while (Date.now() - start < timeout) { const value = await fn(); if (value) return value; await delay(250); } throw new Error("Condition timed out"); }
async function launch() {
  const current = await electron.launch({ executablePath: exe, args: ["--remote-debugging-port=0"], cwd: install, env, timeout: 45000 });
  const page = await current.firstWindow();
  return { app: current, page };
}
function stopFixture() {
  const command = "[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false); Get-CimInstance Win32_Process -Filter \"Name = 'YunyuUpdaterVerification.exe'\" | Where-Object { $_.ExecutablePath -eq '"+exe.replace(/'/g,"''")+"' } | ForEach-Object { Stop-Process -Id $_.ProcessId -ErrorAction SilentlyContinue }";
  execFileSync("powershell.exe",["-NoProfile","-Command",command],{windowsHide:true});
}
async function prepareInstalled() {
  stopFixture();
  await delay(500);
  fs.mkdirSync(output, { recursive: true });
  {
    const source = path.join(fixture.root, "output-" + fixture.oldVersion + "/win-unpacked").replace(/'/g, "''");
    execFileSync("powershell.exe", ["-NoProfile", "-Command", "New-Item -ItemType Directory -Force -Path '"+install.replace(/'/g,"''")+"' | Out-Null; Get-ChildItem -LiteralPath '"+source+"' -Force | Copy-Item -Destination '"+install.replace(/'/g,"''")+"' -Recurse -Force"], {windowsHide:true});
  }
  fs.mkdirSync(profile, { recursive: true });
  const oldState = path.join(cache, "update-state.json");
  if (fs.existsSync(oldState)) fs.renameSync(oldState, oldState + ".previous-" + Date.now());
  fs.writeFileSync(path.join(profile,"login-preferences.json"),JSON.stringify({[BASE]:{username:"updater-fixture",remember:true}}));
  assert.equal(versionOf(exe), fixture.oldVersion);
}
async function main() {
  console.log("Preparing isolated update fixture");
  await prepareInstalled();
  console.log("Old executable staged");
  const sha = crypto.createHash("sha256").update(fs.readFileSync(installer)).digest("hex");
  const server = http.createServer((req,res) => {
    const json = value => { res.setHeader("Content-Type","application/json");res.end(JSON.stringify(value)); };
    if(req.url.startsWith("/api/auth/status")) return json({authenticated:true,public_mode:true,user:{username:"updater-fixture"}});
    if(req.url.startsWith("/api/startup-check")) return json({required_ok:true,checks:[{key:"fixture",label:"独立更新测试服务",status:"pass",required:true,message:"ready"}]});
    if(req.url.startsWith("/api/desktop-client/update")) return json({latest_version:offeredVersion,current_version:new URL(req.url,BASE).searchParams.get("current"),update_available:true,installer_ready:true,filename:path.basename(installer),download_url:"/installer.exe",sha256:sha,size_bytes:fs.statSync(installer).size,changelog:{items:["修复静默更新并自动重新打开客户端"]}});
    if(req.url === "/installer.exe") { res.setHeader("Content-Length",fs.statSync(installer).size);return fs.createReadStream(installer).pipe(res); }
    if(req.url.startsWith("/app")) { res.setHeader("Content-Type","text/html; charset=utf-8");return res.end('<!doctype html><html><body><h1>更新验收工作台</h1><p>只使用本机测试服务</p></body></html>'); }
    res.writeHead(404);res.end();
  });
  await new Promise(resolve=>server.listen(fixture.port,"127.0.0.1",resolve));
  try {
    // A running workbench receives a main-process reminder when a release appears.
    let shell=await launch();app=shell.app;
    await shell.page.waitForURL(BASE+"/app");
    await app.evaluate(({dialog})=>{globalThis.testPrompts=[];dialog.showMessageBox=async(_win,options)=>{globalThis.testPrompts.push(options);return {response:1};};});
    offeredVersion=targetVersion;
    await until(async()=> (await app.evaluate(()=>globalThis.testPrompts.length))>0,15000);
    const prompt=await app.evaluate(()=>globalThis.testPrompts[0]);assert(prompt.message.includes(targetVersion));
    await app.close();app=null;
    // Startup automatically exposes the update dialog, without opening settings.
    // Do not let Playwright own this process: its Electron launcher cleans up the
    // whole process tree on exit, including the independent update helper.
    const rawClient = spawn(exe, ["--remote-debugging-port=9266"], { cwd: install, env, stdio: "ignore", windowsHide: true });
    browser = await until(async () => chromium.connectOverCDP("http://127.0.0.1:9266").catch(() => null), 30000);
    shell = { page: browser.contexts()[0].pages()[0] };
    await shell.page.locator("#settingsModal:not([hidden])").waitFor();
    assert((await shell.page.locator("#updateNote").textContent()).includes(targetVersion));
    await shell.page.screenshot({path:path.join(output,"automatic-update-prompt.png"),animations:"disabled"});
    // Seed a harmless test cookie and verify that the same profile survives update.
    await shell.page.context().addCookies([{url:BASE,name:"update-fixture",value:"profile-survives",expires:Math.floor(Date.now()/1000)+30*86400}]);
    const closed = Promise.race([new Promise(resolve => rawClient.once("exit", resolve)), delay(30000).then(async () => { throw Error("Client did not exit: " + await shell.page.locator("#updateNote").textContent()); })]);
    await shell.page.locator("#downloadBtn").click();
    await closed;app=null;
    await browser.close(); browser=null;
    await until(()=>["installed","complete"].includes(readUpdateState(cache)?.status),120000);
    assert.equal(versionOf(exe),targetVersion);
    // The update helper must restart the actual new executable without test control.
    const restarted=await until(()=>{
      try{const value=JSON.parse(execFileSync("powershell.exe",["-NoProfile","-Command","[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false); Get-CimInstance Win32_Process -Filter \"Name = 'YunyuUpdaterVerification.exe'\" | Select-Object ProcessId,ParentProcessId,ExecutablePath,CommandLine | ConvertTo-Json -Compress"],{encoding:"utf8",windowsHide:true}));return (Array.isArray(value)?value:[value]).find(p=>p.ExecutablePath===exe && !p.CommandLine.includes("--type="));}catch{return null;}
    },30000);
    assert(restarted);
    await until(()=>readUpdateState(cache)?.status === "complete", 30000);
    assert.equal(JSON.parse(fs.readFileSync(path.join(profile,"login-preferences.json"),"utf8"))[BASE].username,"updater-fixture");
    const state=readUpdateState(cache);assert(["installed","complete"].includes(state.status));
    // Stop only this test executable, never the user's installed client.
    stopFixture();
    // Exercise a genuine post-handoff installation failure without touching the
    // production installation. where.exe exits nonzero for NSIS arguments.
    const fakeParent=spawn(process.execPath,["-e","setInterval(()=>{},1000)"],{stdio:"ignore",windowsHide:true});
    try {
      await startUpdateRunner({cacheDir:cache,installerPath:path.join(process.env.SystemRoot,"System32","where.exe"),installDir:install,exePath:exe,targetVersion,currentPid:fakeParent.pid});
    } finally { fakeParent.kill(); }
    await until(()=>readUpdateState(cache)?.status === "failed",20000);
    await delay(1500);
    stopFixture();
    const recovered=await launch();app=recovered.app;
    await recovered.page.locator("#settingsModal:not([hidden])").waitFor();
    assert((await recovered.page.locator("#updateNote").textContent()).includes("上次更新未完成"));
    assert.equal(await app.evaluate(({app})=>app.getVersion()),targetVersion);
    const retainedCookies=await app.evaluate(async({session},base)=>session.defaultSession.cookies.get({url:base,name:"update-fixture"}),BASE);
    assert.equal(retainedCookies[0]?.value,"profile-survives");
    await recovered.page.screenshot({path:path.join(output,"update-failure-recovery.png"),animations:"disabled"});
    const checks=["workbench proactive reminder","startup proactive dialog","PowerShell 5.1","Chinese and spaced paths","NSIS silent install","actual executable version","automatic new process restart","profile and cookies preserved","installer failure persisted","visible recovery message"];
    fs.writeFileSync(path.join(output,"result.json"),JSON.stringify({ok:true,from:fixture.oldVersion,to:targetVersion,installDirectory:install,profile,checks},null,2));
    console.log(JSON.stringify({ok:true,version:versionOf(exe),restartedPid:restarted.ProcessId,checks,output}));
  } finally { if(browser) await browser.close().catch(()=>{}); if(app) await app.close().catch(()=>{});stopFixture();server.closeAllConnections();await new Promise(resolve=>server.close(resolve)); }
}
main().catch(e=>{console.error(e);process.exitCode=1;});
