const assert = require("assert");
const fs = require("fs");
const path = require("path");
const { accountBrowserScope, normalizeServerUrl, sameOriginUrl } = require("../desktop-app/server-security");
const { normalizeProxyInput, proxyFieldsFromRules } = require("../desktop-app/account-browser");
const { normalizeAccountEnvironment, permissionAllowed } = require("../desktop-app/account-environment");
const { analyzeEnvironment, classifyAddress, extractIp, summarizeIceCandidates } = require("../desktop-app/fingerprint-audit");

function main() {
  assert.equal(normalizeServerUrl("http://127.0.0.1:8877/"), "");
  assert.equal(normalizeServerUrl("http://127.0.0.1:8877/", true), "http://127.0.0.1:8877");
  assert.equal(normalizeServerUrl("http://192.168.1.100:8877", true), "http://192.168.1.100:8877");
  assert.equal(normalizeServerUrl("https://api.example.com/workbench"), "https://api.example.com/workbench");
  for (const value of [
    "file:///C:/Windows/system32",
    "http://example.com:8877",
    "http://192.168.1.100:8877",
    "http://169.254.169.254/latest",
    "http://metadata.google.internal/",
    "http://user:password@192.168.1.100:8877",
    "http://192.168.1.100:8877/?token=secret",
  ]) {
    assert.equal(normalizeServerUrl(value), "", value);
  }
  assert.equal(
    sameOriginUrl("http://127.0.0.1:8877", "/api/desktop-client/download/latest", true),
    "http://127.0.0.1:8877/api/desktop-client/download/latest",
  );
  assert.equal(sameOriginUrl("http://127.0.0.1:8877", "https://evil.example/update.exe"), "");
  const firstScope = accountBrowserScope("same-account", "https://workbench.example.com");
  const secondScope = accountBrowserScope("same-account", "https://other.example.com");
  assert.match(firstScope, /^[a-f0-9]{32}$/);
  assert.notEqual(firstScope, secondScope);
  assert.equal(accountBrowserScope("same-account", "https://workbench.example.com/path"), firstScope);
  assert.equal(accountBrowserScope("../same-account", "https://workbench.example.com"), "");
  assert.deepEqual(normalizeProxyInput({ proxyProtocol: "socks5", proxyHost: "127.0.0.1", proxyPort: "1080" }), {
    proxyProtocol: "socks5", proxyHost: "127.0.0.1", proxyPort: "1080", proxyRules: "socks5://127.0.0.1:1080",
  });
  assert.deepEqual(proxyFieldsFromRules("http://proxy.example.test:8080"), {
    proxyProtocol: "http", proxyHost: "proxy.example.test", proxyPort: "8080", proxyRules: "http://proxy.example.test:8080",
  });
  assert(proxyFieldsFromRules("http://user:password@proxy.example.test:8080").error);
  assert(normalizeProxyInput({ proxyProtocol: "ftp", proxyHost: "127.0.0.1", proxyPort: "21" }).error);
  assert(normalizeProxyInput({ proxyProtocol: "http", proxyHost: "127.0.0.1", proxyPort: "0" }).error);
  assert.deepEqual(normalizeAccountEnvironment({}), {
    environmentProfile: "strict",
    webRtcPolicy: "disable_non_proxied_udp",
    denyPermissions: true,
    signals: "native",
  });
  assert.equal(normalizeAccountEnvironment({ environmentProfile: "balanced" }).webRtcPolicy, "default_public_interface_only");
  assert.equal(normalizeAccountEnvironment(
    { environmentProfile: "strict" },
    { environmentProfile: "balanced", webRtcPolicy: "default_public_interface_only" },
  ).webRtcPolicy, "disable_non_proxied_udp");
  assert.equal(normalizeAccountEnvironment({ webRtcPolicy: "invalid" }).webRtcPolicy, "disable_non_proxied_udp");
  assert.equal(permissionAllowed("notifications"), false);
  assert.equal(permissionAllowed("geolocation"), false);
  assert.equal(permissionAllowed("clipboard-read"), false);
  assert.equal(permissionAllowed("clipboard-sanitized-write"), true);
  const mainSource = fs.readFileSync(path.join(__dirname, "..", "desktop-app", "main.js"), "utf8");
  const serverConfigSource = fs.readFileSync(path.join(__dirname, "..", "desktop-app", "server-config.js"), "utf8");
  assert(mainSource.includes("candidates.unshift(process.env.YUNYU_PROJECT_ROOT);"));
  assert(mainSource.includes("if (!app.isPackaged) candidates.unshift(process.cwd());"));
  assert(mainSource.includes("dirs.push(process.cwd(), __dirname, path.join(__dirname, \"..\"));"));
  assert(!mainSource.includes("const dirs = [process.cwd(), path.dirname(process.execPath)"));
  assert(mainSource.includes("fs.lstatSync(launcher)"));
  assert(mainSource.includes("launcherStat.isFile()"));
  assert(mainSource.includes("launcherStat.isSymbolicLink()"));
  assert(mainSource.includes("const environmentCandidates = ["));
  assert(mainSource.includes("resolveServerCandidates({"));
  assert(serverConfigSource.includes("if (environment.length) return environment;"));
  // LAN candidates are discovery hints only. Only the server actually selected
  // by the startup flow may receive workbench IPC privileges.
  assert(mainSource.includes("const selected = normalizeServerUrl(selectedServerUrl);"));
  assert(mainSource.includes("new URL(rendererUrl(event)).origin === new URL(selected).origin"));
  assert(!mainSource.includes("return getServerCandidates().some((candidate) => origin === new URL(candidate).origin);"));
  assert(mainSource.includes("function accountBrowserScope(accountId, serverUrl = \"\")"));
  assert(mainSource.includes("persist:yunyu-publish-v2-${scope}"));
  assert(mainSource.includes("configureAccountSession(accountSession)"));
  assert(mainSource.includes("applyWebRtcPolicy(accountWindow.webContents, profile)"));
  assert(mainSource.includes("environment: profile"));
  assert(mainSource.includes("const previous = profiles[profileKey] || {};"));
  assert(mainSource.includes("setAccountBrowserProxy(accountId, profile, authorization.serverUrl)"));
  assert(mainSource.includes('ipcMain.handle("client:test-account-browser-proxy"'));
  assert(mainSource.includes('ipcMain.handle("client:clear-account-browser-data"'));
  assert(!mainSource.includes("persist:yunyu-publish-${accountId}"));
  assert(mainSource.includes("waitForBackend(45000, LOCAL_SERVER_URL)"));
  assert(mainSource.includes('ipcMain.handle("client:audit-account-environment"'));
  assert(mainSource.includes("async function auditAccountEnvironment(payload = {})"));
  assert(mainSource.includes("accountBrowserAuxiliaryScopes.set(auditWebContentsId, scope)"));
  assert(mainSource.includes("function accountBrowserScopeForWebContents(webContents)"));

  // 环境自检只读取浏览器公开信号，任何指纹伪装钩子都不允许出现在这里。
  assert.equal(classifyAddress("127.0.0.1"), "loopback");
  assert.equal(classifyAddress("10.0.0.8"), "private");
  assert.equal(classifyAddress("172.16.4.9"), "private");
  assert.equal(classifyAddress("172.32.4.9"), "public");
  assert.equal(classifyAddress("192.168.1.100"), "private");
  assert.equal(classifyAddress("169.254.1.1"), "link-local");
  assert.equal(classifyAddress("100.64.1.1"), "carrier-grade-nat");
  assert.equal(classifyAddress("8.8.8.8"), "public");
  assert.equal(classifyAddress("a1b2c3d4-0000-4000-8000-000000000000.local"), "mdns");
  assert.equal(classifyAddress("::1"), "loopback");
  assert.equal(classifyAddress("fd00::1"), "private");
  assert.equal(classifyAddress("2606:4700::1111"), "public");
  assert.equal(classifyAddress("not-an-address"), "unknown");
  assert.equal(extractIp('{"ip":"203.0.113.9"}'), "203.0.113.9");
  assert.equal(extractIp("203.0.113.9\n"), "203.0.113.9");
  assert.equal(extractIp("<html><body>203.0.113.9</body></html>"), "203.0.113.9");
  assert.equal(extractIp("no address here"), "");
  const mdnsSummary = summarizeIceCandidates([
    "candidate:1 1 udp 2122260223 a1b2c3d4-0000-4000-8000-000000000000.local 50000 typ host generation 0",
  ]);
  assert.equal(mdnsSummary.count, 1);
  assert.equal(mdnsSummary.maskedAsMdns, true);
  assert.equal(mdnsSummary.exposesPublic, false);
  assert.equal(mdnsSummary.exposesPrivate, false);
  const leakedSummary = summarizeIceCandidates([
    "candidate:2 1 udp 1677729535 203.0.113.9 50000 typ srflx raddr 0.0.0.0 rport 0",
  ]);
  assert.deepEqual(leakedSummary.types, ["srflx"]);
  assert.equal(leakedSummary.exposesPublic, true);
  const sampleReport = analyzeEnvironment({
    collectedAt: "2026-01-01T00:00:00.000Z",
    durationMs: 1200,
    surface: {
      navigator: { language: "zh-CN", languages: ["zh-CN"], hardwareConcurrency: 16 },
      screen: { width: 1920, height: 1080, devicePixelRatio: 1 },
      intl: { timeZone: "Asia/Shanghai" },
      graphics: { canvas: { ok: true, hash: "abcdef01" }, webgl: { ok: true, vendor: "Google Inc.", renderer: "ANGLE" } },
      media: { audio: { ok: true, hash: "deadbeef" }, voices: { count: 3 } },
      fonts: { detected: ["Arial"], probed: 10 },
    },
    network: { iceCandidates: leakedSummary.addresses.length ? ["candidate:2 1 udp 1677729535 203.0.113.9 50000 typ srflx"] : [] },
  }, { accountId: "acc-1", egress: { ip: "203.0.113.9", source: "api.ipify.org" } });
  assert.equal(sampleReport.schema, "yunyu.environment-audit/1");
  assert(sampleReport.findings.some((item) => item.code === "webrtc-public" && item.level === "warn"));
  assert(sampleReport.findings.some((item) => item.code === "egress-ok"));
  assert(sampleReport.findings.some((item) => item.code === "locale-exposed"));
  assert.equal(sampleReport.webrtc.exposesPublic, true);
  assert(sampleReport.notes.some((note) => note.includes("不修改")));
  const failedEgress = analyzeEnvironment({ surface: {} }, { accountId: "acc-2", egress: { error: "代理不可达" } });
  assert(failedEgress.findings.some((item) => item.code === "egress-failed" && item.level === "warn"));
  const auditModuleSource = fs.readFileSync(path.join(__dirname, "..", "desktop-app", "fingerprint-audit.js"), "utf8");
  const auditPageSource = fs.readFileSync(path.join(__dirname, "..", "desktop-app", "fingerprint-audit.html"), "utf8");
  for (const source of [auditModuleSource, auditPageSource]) {
    for (const banned of [
      "Object.defineProperty",
      "navigator.webdriver =",
      "navigator.__proto__",
      "toDataURL =",
      "getImageData =",
      "HTMLCanvasElement.prototype",
      "WebGLRenderingContext.prototype",
      "RTCPeerConnection.prototype",
    ]) {
      assert(!source.includes(banned), `指纹自检不得包含伪装钩子：${banned}`);
    }
  }
  console.log("OK");
}

main();
