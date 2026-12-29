const { app, BrowserWindow, dialog, ipcMain, safeStorage, screen, session } = require("electron");
const { spawn } = require("child_process");
const fs = require("fs");
const path = require("path");
const { pathToFileURL } = require("url");
const { accountBrowserScope: scopedAccountBrowserScope, normalizeServerUrl: normalizeRemoteServerUrl, sameOriginUrl: sameOriginServerUrl } = require("./server-security");
const { SERVER_CONFIG_FILENAMES, clearUserServerConfigFiles, resolveServerCandidates } = require("./server-config");
const { normalizeProxyInput } = require("./account-browser");
const { applyWebRtcPolicy, configureAccountSession, normalizeAccountEnvironment } = require("./account-environment");
const { EGRESS_PROBE_URLS, analyzeEnvironment, auditPagePath, extractIp } = require("./fingerprint-audit");
const { downloadInstaller: downloadInstallerFile } = require("./update-download");
const { readUpdateState, saveUpdateState, startUpdateRunner } = require("./update-runner");

const { readLoginPreferences, saveLoginPreferences } = require("./login-preferences");
const { publishingAccess } = require("./publishing-access");

const LOCAL_SERVER_URL = "http://127.0.0.1:8877";
const DEFAULT_PUBLIC_SERVER_URL = "https://workbench.example.invalid";
function localServerFallbackEnabled() {
  return ["1", "true", "yes", "on"].includes(String(process.env.YUNYU_ALLOW_LOCAL_SERVER_START || "").trim().toLowerCase());
}

function normalizeServerUrl(value) {
  return normalizeRemoteServerUrl(value, localServerFallbackEnabled());
}

let mainWindow;
let selectedServerUrl = "";
let updateInProgress = false;
let startRequestedUpdate = false;
let updatePromptOpen = false;
let lastUpdateCheck = 0;
let updateSnoozeUntil = 0;
let backendStartProcess = null;
let lastSuccessfulProbe = null;
const accountBrowserWindows = new Map();
// 环境自检窗口复用账号分区，但不出现在账号浏览器列表里。
const accountBrowserAuxiliaryScopes = new Map();
const PLATFORM_BROWSER_URLS = {
  douyin: "https://creator.douyin.com/",
  xiaohongshu: "https://creator.xiaohongshu.com/",
  shipinhao: "https://channels.weixin.qq.com/",
  kuaishou: "https://cp.kuaishou.com/",
  bilibili: "https://member.bilibili.com/",
  tiktok: "https://www.tiktok.com/upload",
};
const PLATFORM_BROWSER_HOSTS = {
  douyin: ["creator.douyin.com", "douyin.com"],
  xiaohongshu: ["creator.xiaohongshu.com", "xiaohongshu.com"],
  shipinhao: ["channels.weixin.qq.com", "weixin.qq.com", "wechat.com"],
  kuaishou: ["cp.kuaishou.com", "kuaishou.com"],
  bilibili: ["bilibili.com"],
  tiktok: ["tiktok.com", "tiktokcdn.com"],
};
const PROXY_TEST_URL = "https://api.ipify.org?format=json";

if (process.env.YUNYU_ELECTRON_TEST === "1" && process.env.YUNYU_ELECTRON_TEST_USER_DATA) {
  const testUserData = path.resolve(process.env.YUNYU_ELECTRON_TEST_USER_DATA);
  fs.mkdirSync(testUserData, { recursive: true });
  app.setPath("userData", testUserData);
  // A testing build must be runnable beside the user's installed client.
  // Electron hashes the default userData path for its singleton name, so a
  // distinct test path is required before requesting the lock.
  app.setAppUserModelId("cloud.yunyu.shortvideo.factory.client.test");
}

const hasSingleInstanceLock = process.env.YUNYU_ELECTRON_TEST === "1"
  ? true
  : app.requestSingleInstanceLock();
if (!hasSingleInstanceLock) {
  app.quit();
} else {
  app.on("second-instance", () => {
    if (!mainWindow || mainWindow.isDestroyed()) return;
    if (mainWindow.isMinimized()) mainWindow.restore();
    mainWindow.show();
    mainWindow.focus();
  });
}

function sleep(milliseconds) {
  return new Promise((resolve) => setTimeout(resolve, milliseconds));
}

function projectRootCandidates() {
  const candidates = [path.resolve(__dirname, "..")];
  // Environment variables and the current directory are useful for local
  // development. A packaged client may use an explicitly configured project
  // root, but never falls back to another machine's historical path.
  candidates.unshift(process.env.YUNYU_PROJECT_ROOT);
  if (!app.isPackaged) candidates.unshift(process.cwd());
  return Array.from(new Set(candidates.filter(Boolean)));
}

function findLocalBackendLauncher() {
  for (const root of projectRootCandidates()) {
    const resolvedRoot = path.resolve(root);
    const launcher = path.join(resolvedRoot, "dist", "launcher", "YunyuShortvideoFactory.exe");
    const projectMarker = path.join(resolvedRoot, "pyproject.toml");
    const launcherSource = path.join(resolvedRoot, "scripts", "launcher.py");
    try {
      const rootStat = fs.statSync(resolvedRoot);
      const launcherStat = fs.lstatSync(launcher);
      if (
        rootStat.isDirectory()
        && launcherStat.isFile()
        && !launcherStat.isSymbolicLink()
        && fs.statSync(projectMarker).isFile()
        && fs.statSync(launcherSource).isFile()
      ) {
        return { root: resolvedRoot, launcher };
      }
    } catch {
      // Ignore missing or incomplete candidates and continue with the allowlist.
    }
  }
  return null;
}

async function waitForBackend(timeoutMs = 45000, preferredServerUrl = "") {
  const deadline = Date.now() + timeoutMs;
  let lastResult = null;
  const preferred = normalizeServerUrl(preferredServerUrl);
  while (Date.now() < deadline) {
    lastResult = preferred ? await probeCandidate(preferred) : await probeServer();
    if (lastResult.ok) return lastResult;
    await sleep(700);
  }
  return lastResult || { ok: false, message: "后端启动超时，请查看主电脑上的启动日志。" };
}

async function startLocalBackend() {
  if (!localServerFallbackEnabled()) {
    return {
      ok: false,
      message: "本机服务启动仅用于开发或应急。正式使用请填写远程服务器的 HTTPS 地址。",
      candidates: getServerCandidates(),
    };
  }
  const existing = await probeServer();
  if (existing.ok) return { ...existing, started: false, message: "后端已经在运行。" };

  if (backendStartProcess && backendStartProcess.exitCode === null) {
    const result = await waitForBackend(45000, LOCAL_SERVER_URL);
    return result.ok ? { ...result, started: true } : result;
  }

  const target = findLocalBackendLauncher();
  if (!target) {
    return {
      ok: false,
      message: "没有找到本机后端启动器。请先安装服务器组件，或在设置中填写主电脑地址。",
      candidates: getServerCandidates(),
    };
  }

  try {
    backendStartProcess = spawn(
      target.launcher,
      ["--lan", "--server-only"],
      {
        cwd: target.root,
        detached: true,
        stdio: "ignore",
        windowsHide: true,
      }
    );
    backendStartProcess.unref();
    backendStartProcess.once("exit", () => {
      backendStartProcess = null;
    });
    // When this client starts the local launcher, do not let a reachable LAN
    // candidate win the race and bind the login cookie to the wrong origin.
    const result = await waitForBackend(45000, LOCAL_SERVER_URL);
    return result.ok
      ? { ...result, started: true, launcher: target.launcher }
      : { ...result, launcher: target.launcher };
  } catch (error) {
    backendStartProcess = null;
    return {
      ok: false,
      message: `后端启动失败：${error && error.message ? error.message : "无法启动启动器"}`,
      launcher: target.launcher,
    };
  }
}

function readServerConfigFile(filePath) {
  try {
    if (!fs.existsSync(filePath)) return [];
    const raw = fs.readFileSync(filePath, "utf8").trim();
    if (!raw) return [];
    if (filePath.toLowerCase().endsWith(".json")) {
      const payload = JSON.parse(raw);
      return [
        payload.serverUrl,
        payload.server_url,
        payload.baseUrl,
        payload.base_url,
        ...(Array.isArray(payload.candidates) ? payload.candidates : []),
      ];
    }
    return raw.split(/\r?\n/).map((line) => line.replace(/#.*/, "").trim());
  } catch {
    return [];
  }
}

function serverConfigDirs() {
  const dirs = [path.dirname(process.execPath), app.getPath("userData")];
  if (app.isPackaged) {
    dirs.push(path.join(process.resourcesPath || "", "app"));
  } else {
    dirs.push(process.cwd(), __dirname, path.join(__dirname, ".."));
  }
  return Array.from(new Set(dirs.filter(Boolean)));
}

function getServerCandidates() {
  const environmentCandidates = [
    process.env.YUNYU_DESKTOP_SERVER_URL,
    process.env.YUNYU_SERVER_URL,
    process.env.YUNYU_BASE_URL,
  ];

  const userDataDir = app.getPath("userData");
  const userConfigured = SERVER_CONFIG_FILENAMES.flatMap((filename) =>
    readServerConfigFile(path.join(userDataDir, filename))
  );

  const legacyConfigured = [];

  for (const dir of serverConfigDirs()) {
    if (path.resolve(dir) === path.resolve(userDataDir)) continue;
    for (const filename of SERVER_CONFIG_FILENAMES) {
      legacyConfigured.push(...readServerConfigFile(path.join(dir, filename)));
    }
  }

  return resolveServerCandidates({
    environmentCandidates,
    userConfigured,
    legacyConfigured,
    localFallbackEnabled: localServerFallbackEnabled(),
    localServerUrl: LOCAL_SERVER_URL,
    defaultPublicServerUrl: DEFAULT_PUBLIC_SERVER_URL,
  });
}

function userServerConfigPath() {
  return path.join(app.getPath("userData"), "server-url.txt");
}

function saveServerUrl(value) {
  const normalized = normalizeServerUrl(value);
  if (!normalized) {
    return { ok: false, message: "请输入远程服务器的 HTTPS 地址；开发或应急模式下可配置本机/局域网地址。" };
  }
  fs.mkdirSync(app.getPath("userData"), { recursive: true });
  fs.writeFileSync(userServerConfigPath(), `${normalized}\n`, "utf8");
  selectedServerUrl = normalized;
  lastSuccessfulProbe = null;
  return { ok: true, serverUrl: normalized, candidates: getServerCandidates() };
}

function resetServerUrl() {
  clearUserServerConfigFiles(app.getPath("userData"));
  selectedServerUrl = "";
  lastSuccessfulProbe = null;
  return { ok: true, serverUrl: getServerCandidates()[0] || "", candidates: getServerCandidates() };
}

function safeAccountId(value) {
  const raw = String(value || "").trim();
  if (!raw || raw.length > 40 || !/^[a-zA-Z0-9_-]+$/.test(raw)) return "";
  return raw;
}

function accountBrowserScope(accountId, serverUrl = "") {
  const account = safeAccountId(accountId);
  const normalized = normalizeServerUrl(serverUrl || selectedServerUrl);
  if (!account || !normalized) return "";
  return scopedAccountBrowserScope(account, normalized, localServerFallbackEnabled());
}

function accountBrowserProfileKey(accountId, serverUrl = "") {
  const scope = accountBrowserScope(accountId, serverUrl);
  return scope ? `v2:${scope}` : "";
}

function accountBrowserProfilesPath() {
  return path.join(app.getPath("userData"), "account-browser-profiles.json");
}

function loadAccountBrowserProfiles() {
  try {
    const value = JSON.parse(fs.readFileSync(accountBrowserProfilesPath(), "utf8"));
    return value && typeof value === "object" ? value : {};
  } catch {
    return {};
  }
}

function saveAccountBrowserProfiles(profiles) {
  fs.mkdirSync(app.getPath("userData"), { recursive: true });
  fs.writeFileSync(accountBrowserProfilesPath(), JSON.stringify(profiles, null, 2), "utf8");
}

function encryptLocalSecret(value) {
  const text = String(value || "");
  if (!text || !safeStorage.isEncryptionAvailable()) return "";
  return safeStorage.encryptString(text).toString("base64");
}

function decryptLocalSecret(value) {
  try {
    return value && safeStorage.isEncryptionAvailable() ? safeStorage.decryptString(Buffer.from(value, "base64")) : "";
  } catch {
    return "";
  }
}

function publicAccountBrowserProfile(accountId, profile = {}, serverUrl = "") {
  const scope = accountBrowserScope(accountId, serverUrl);
  return {
    accountId,
    platform: profile.platform || "douyin",
    proxyRules: profile.proxyRules || "",
    proxyBypassRules: profile.proxyBypassRules || "<-loopback>",
    proxyUsername: profile.proxyUsername || "",
    proxyProtocol: profile.proxyProtocol || (profile.proxyRules ? "http" : "direct"),
    proxyHost: profile.proxyHost || "",
    proxyPort: profile.proxyPort || "",
    hasProxyPassword: Boolean(profile.proxyPasswordEncrypted),
    egressIp: profile.egressIp || "",
    proxyTestStatus: profile.proxyTestStatus || "",
    lastProxyTestAt: profile.lastProxyTestAt || "",
    environmentProfile: profile.environmentProfile || "strict",
    webRtcPolicy: profile.webRtcPolicy || "disable_non_proxied_udp",
    permissionsPolicy: "deny-ambient",
    signalMode: "native",
    lastAuditAt: profile.lastAuditAt || "",
    auditWarningCount: Number(profile.auditWarningCount || 0),
    lastOpenedAt: profile.lastOpenedAt || "",
    partition: scope ? `persist:yunyu-publish-v2-${scope}` : "",
    windowOpen: Boolean(scope && accountBrowserWindows.get(scope) && !accountBrowserWindows.get(scope).isDestroyed()),
    sessionPersistent: true,
  };
}

function profileForPayload(payload, previous = {}) {
  const proxy = normalizeProxyInput(payload, previous);
  if (proxy.error) return proxy;
  if (payload.proxyPassword && !safeStorage.isEncryptionAvailable()) {
    return { error: "当前系统不支持安全保存代理密码，请留空密码或改用无认证代理。" };
  }
  return {
    ...previous,
    ...proxy,
    ...normalizeAccountEnvironment(payload, previous),
    proxyBypassRules: String(payload.proxyBypassRules ?? previous.proxyBypassRules ?? "<-loopback>").trim().slice(0, 240),
    proxyUsername: String(payload.proxyUsername ?? previous.proxyUsername ?? "").trim().slice(0, 120),
    proxyPasswordEncrypted: payload.proxyPassword ? encryptLocalSecret(payload.proxyPassword) : (previous.proxyPasswordEncrypted || ""),
  };
}

async function setAccountBrowserProxy(accountId, profile, serverUrl = selectedServerUrl) {
  const scope = accountBrowserScope(accountId, serverUrl);
  if (!scope) throw new Error("当前工作台来源不可用。");
  const accountSession = session.fromPartition(`persist:yunyu-publish-v2-${scope}`, { cache: true });
  await accountSession.setProxy(profile.proxyRules ? { proxyRules: profile.proxyRules, proxyBypassRules: profile.proxyBypassRules } : { mode: "direct" });
  return configureAccountSession(accountSession);
}

function isAllowedAccountBrowserUrl(platform, value) {
  try {
    const target = new URL(String(value || ""));
    if (target.protocol !== "https:") return false;
    const hostname = target.hostname.toLowerCase().replace(/\.$/, "");
    return (PLATFORM_BROWSER_HOSTS[platform] || []).some((domain) => (
      hostname === domain || hostname.endsWith(`.${domain}`)
    ));
  } catch {
    return false;
  }
}

async function authorizedPublishingAccounts(operatingAccountId) {
  const base = normalizeServerUrl(selectedServerUrl || getServerCandidates()[0] || "");
  if (!base) return { ok: false, message: "当前服务地址不可用。" };
  const cookie = await sessionCookieHeader(base);
  return publishingAccess(base, operatingAccountId, cookie ? { headers: { Cookie: cookie } } : {}, fetchJsonWithTimeout);
}

async function authorizeAccountBrowser(accountId, operatingAccountId) {
  const result = await authorizedPublishingAccounts(operatingAccountId);
  if (!result.ok) return result;
  const account = result.accounts.find((item) => String(item.id || "") === accountId);
  return account ? { ok: true, account, serverUrl: result.serverUrl }
    : { ok: false, message: "平台账号不存在、未授权或已归档。" };
}

async function accountBrowserStatus(accountIds = [], operatingAccountId = "") {
  const profiles = loadAccountBrowserProfiles();
  const ids = new Set(Array.isArray(accountIds) ? accountIds.map(safeAccountId).filter(Boolean) : []);
  const result = await authorizedPublishingAccounts(operatingAccountId);
  return {
    supported: true,
    profiles: result.ok ? result.accounts.filter((item) => ids.has(item.id)).map((item) => {
      const key = accountBrowserProfileKey(item.id, result.serverUrl);
      return publicAccountBrowserProfile(item.id, profiles[key] || {}, result.serverUrl);
    }) : [],
  };
}

async function openAccountBrowser(payload = {}) {
  const accountId = safeAccountId(payload.accountId);
  if (!accountId) return { ok: false, message: "发布账号 ID 无效。" };
  const platform = Object.prototype.hasOwnProperty.call(PLATFORM_BROWSER_URLS, payload.platform) ? payload.platform : "douyin";
  const authorization = await authorizeAccountBrowser(accountId, payload.operatingAccountId);
  if (!authorization.ok) return authorization;
  const accountPlatform = String(authorization.account?.platform || "").trim();
  if (accountPlatform && accountPlatform !== platform) {
    return { ok: false, message: "请选择与发布账号一致的平台。" };
  }
  const scope = accountBrowserScope(accountId, authorization.serverUrl);
  const profileKey = accountBrowserProfileKey(accountId, authorization.serverUrl);
  if (!scope || !profileKey) return { ok: false, message: "当前工作台来源不可用。" };
  const profiles = loadAccountBrowserProfiles();
  // Scope profiles and platform sessions to the selected workbench origin.
  const previous = profiles[profileKey] || {};
  const profile = profileForPayload(payload, previous);
  if (profile.error) return { ok: false, message: profile.error };
  profile.platform = platform;
  profile.lastOpenedAt = new Date().toISOString();
  profiles[profileKey] = profile;
  saveAccountBrowserProfiles(profiles);

  const accountSession = await setAccountBrowserProxy(accountId, profile, authorization.serverUrl);
  const existing = accountBrowserWindows.get(scope);
  if (existing && !existing.isDestroyed()) {
    applyWebRtcPolicy(existing.webContents, profile);
    existing.show(); existing.focus();
    return { ok: true, profile: publicAccountBrowserProfile(accountId, profile, authorization.serverUrl), reused: true };
  }

  const partition = `persist:yunyu-publish-v2-${scope}`;
  const accountWindow = new BrowserWindow({
    width: 1180, height: 820, minWidth: 880, minHeight: 620,
    title: `云屿账号浏览器 · ${platform}`,
    backgroundColor: "#f4f6f4", autoHideMenuBar: true,
    webPreferences: { partition, contextIsolation: true, nodeIntegration: false, sandbox: true },
  });
  applyWebRtcPolicy(accountWindow.webContents, profile);
  accountBrowserWindows.set(scope, accountWindow);
  accountWindow.on("closed", () => accountBrowserWindows.delete(scope));
  accountWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (isAllowedAccountBrowserUrl(platform, url)) accountWindow.loadURL(url);
    return { action: "deny" };
  });
  accountWindow.webContents.on("will-navigate", (event, url) => {
    if (isAllowedAccountBrowserUrl(platform, url)) return;
    event.preventDefault();
  });
  accountWindow.webContents.on("will-redirect", (event, url) => {
    if (isAllowedAccountBrowserUrl(platform, url)) return;
    event.preventDefault();
  });
  await accountWindow.loadURL(PLATFORM_BROWSER_URLS[platform]);
  return { ok: true, profile: publicAccountBrowserProfile(accountId, profile, authorization.serverUrl), reused: false };
}

async function testAccountBrowserProxy(payload = {}) {
  const accountId = safeAccountId(payload.accountId);
  if (!accountId) return { ok: false, message: "发布账号 ID 无效。" };
  const authorization = await authorizeAccountBrowser(accountId, payload.operatingAccountId);
  if (!authorization.ok) return authorization;
  const scope = accountBrowserScope(accountId, authorization.serverUrl);
  const profileKey = accountBrowserProfileKey(accountId, authorization.serverUrl);
  const profiles = loadAccountBrowserProfiles();
  const previous = profiles[profileKey] || {};
  const profile = profileForPayload(payload, previous);
  if (profile.error) return { ok: false, message: profile.error };
  profile.platform = String(authorization.account?.platform || payload.platform || "douyin");
  profile.lastProxyTestAt = new Date().toISOString();
  try {
    const accountSession = await setAccountBrowserProxy(accountId, profile, authorization.serverUrl);
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 9000);
    let response;
    try {
      response = await accountSession.fetch(PROXY_TEST_URL, { method: "GET", redirect: "error", signal: controller.signal, headers: { Accept: "application/json" } });
    } finally {
      clearTimeout(timer);
    }
    if (!response.ok) throw new Error(`出口检测返回 ${response.status}`);
    const value = await response.json();
    const ip = String(value?.ip || "").trim();
    if (!ip || !/^[0-9a-fA-F:.]+$/.test(ip)) throw new Error("出口检测没有返回有效 IP");
    profile.egressIp = ip;
    profile.proxyTestStatus = "ok";
    profiles[profileKey] = profile;
    saveAccountBrowserProfiles(profiles);
    return { ok: true, egressIp: ip, profile: publicAccountBrowserProfile(accountId, profile, authorization.serverUrl) };
  } catch (error) {
    profile.egressIp = "";
    profile.proxyTestStatus = "failed";
    profiles[profileKey] = profile;
    saveAccountBrowserProfiles(profiles);
    return { ok: false, message: `代理连接失败：${error?.message || "请检查协议、地址、端口和凭据。"}`, profile: publicAccountBrowserProfile(accountId, profile, authorization.serverUrl) };
  }
}

async function clearAccountBrowserData(payload = {}) {
  const accountId = safeAccountId(payload.accountId);
  if (!accountId) return { ok: false, message: "发布账号 ID 无效。" };
  const authorization = await authorizeAccountBrowser(accountId, payload.operatingAccountId);
  if (!authorization.ok) return authorization;
  const scope = accountBrowserScope(accountId, authorization.serverUrl);
  const existing = accountBrowserWindows.get(scope);
  if (existing && !existing.isDestroyed()) return { ok: false, message: "请先关闭这个账号浏览器窗口，再清理登录状态。" };
  const accountSession = session.fromPartition(`persist:yunyu-publish-v2-${scope}`, { cache: true });
  await accountSession.clearStorageData({ storages: ["appcache", "cookies", "filesystem", "indexdb", "localstorage", "serviceworkers", "websql"] });
  await accountSession.clearCache();
  const profiles = loadAccountBrowserProfiles();
  const profileKey = accountBrowserProfileKey(accountId, authorization.serverUrl);
  const profile = profiles[profileKey] || {};
  profile.lastOpenedAt = "";
  profile.egressIp = "";
  profile.proxyTestStatus = "";
  profile.lastProxyTestAt = "";
  profiles[profileKey] = profile;
  saveAccountBrowserProfiles(profiles);
  return { ok: true, profile: publicAccountBrowserProfile(accountId, profile, authorization.serverUrl) };
}

function accountBrowserScopeForWebContents(webContents) {
  if (!webContents) return "";
  const auxiliary = accountBrowserAuxiliaryScopes.get(webContents.id);
  if (auxiliary) return auxiliary;
  const entry = Array.from(accountBrowserWindows.entries()).find(([, window]) => window.webContents.id === webContents.id);
  return entry ? entry[0] : "";
}

function loadUrlWithin(target, url, timeoutMs) {
  let timer;
  const guard = new Promise((_resolve, reject) => {
    timer = setTimeout(() => reject(new Error("页面加载超时")), timeoutMs);
  });
  return Promise.race([target.loadURL(url), guard]).finally(() => clearTimeout(timer));
}

async function probeEgressIp(auditWindow) {
  const checkedAt = new Date().toISOString();
  for (const url of EGRESS_PROBE_URLS) {
    try {
      await loadUrlWithin(auditWindow, url, 9000);
      const text = await auditWindow.webContents.executeJavaScript("document.body ? document.body.innerText : ''", true);
      const ip = extractIp(text);
      if (ip) return { ip, source: new URL(url).hostname, checkedAt };
    } catch (error) {
      // 一个查询服务不可达时换下一个，两个都失败才判定为检测失败。
    }
  }
  return { ip: "", source: "", checkedAt, error: "无法通过当前网络出口访问外部 IP 查询服务，请检查代理协议、地址、端口和凭据。" };
}

async function auditAccountEnvironment(payload = {}) {
  const accountId = safeAccountId(payload.accountId);
  if (!accountId) return { ok: false, message: "发布账号 ID 无效。" };
  const authorization = await authorizeAccountBrowser(accountId, payload.operatingAccountId);
  if (!authorization.ok) return authorization;
  const scope = accountBrowserScope(accountId, authorization.serverUrl);
  const profileKey = accountBrowserProfileKey(accountId, authorization.serverUrl);
  if (!scope || !profileKey) return { ok: false, message: "当前工作台来源不可用。" };

  const profiles = loadAccountBrowserProfiles();
  const profile = profiles[profileKey] || {};
  await setAccountBrowserProxy(accountId, profile, authorization.serverUrl);

  let auditWindow;
  let auditWebContentsId = 0;
  try {
    auditWindow = new BrowserWindow({
      show: false, width: 1024, height: 720,
      title: "云屿账号环境自检",
      // 自检页是本机 file:// 页面，只读取浏览器公开信号，不写入任何环境参数。
      webPreferences: {
        partition: `persist:yunyu-publish-v2-${scope}`,
        contextIsolation: true, nodeIntegration: false, sandbox: true, backgroundThrottling: false,
      },
    });
    applyWebRtcPolicy(auditWindow.webContents, profile);
    auditWebContentsId = auditWindow.webContents.id;
    accountBrowserAuxiliaryScopes.set(auditWebContentsId, scope);
    await auditWindow.loadFile(auditPagePath());
    const raw = await auditWindow.webContents.executeJavaScript("window.__yunyuCollectEnvironment()", true);
    const egress = await probeEgressIp(auditWindow);
    const report = analyzeEnvironment(raw, {
      accountId,
      accountName: String(authorization.account?.name || ""),
      platform: String(authorization.account?.platform || profile.platform || ""),
      proxyRules: profile.proxyRules || "",
      environment: profile,
      egress,
    });

    profile.lastAuditAt = report.collectedAt;
    profile.auditWarningCount = report.findings.filter((item) => item.level === "warn").length;
    profile.lastProxyTestAt = report.collectedAt;
    if (egress.ip) {
      profile.egressIp = egress.ip;
      profile.proxyTestStatus = "ok";
    } else if (profile.proxyRules) {
      profile.proxyTestStatus = "failed";
    }
    profiles[profileKey] = profile;
    saveAccountBrowserProfiles(profiles);
    return { ok: true, report, profile: publicAccountBrowserProfile(accountId, profile, authorization.serverUrl) };
  } catch (error) {
    return { ok: false, message: `环境自检未完成：${error?.message || "请稍后重试。"}` };
  } finally {
    if (auditWebContentsId) accountBrowserAuxiliaryScopes.delete(auditWebContentsId);
    if (auditWindow && !auditWindow.isDestroyed()) auditWindow.destroy();
  }
}

async function fetchJsonWithTimeout(url, timeoutMs = 3500, options = {}) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetch(url, { ...options, redirect: "error", signal: controller.signal });
    const data = response.headers.get("content-type")?.includes("application/json")
      ? await response.json()
      : null;
    return { response, data };
  } finally {
    clearTimeout(timer);
  }
}

async function sessionCookieHeader(base) {
  try {
    const cookies = await require("electron").session.defaultSession.cookies.get({ url: base });
    return cookies.map((cookie) => `${cookie.name}=${cookie.value}`).join("; ");
  } catch {
    return "";
  }
}

async function flushSessionCookies() {
  const cookieStore = require("electron").session.defaultSession.cookies;
  if (typeof cookieStore.flushStore === "function") {
    await cookieStore.flushStore();
  }
}

async function loginServer(base, username, password, remember = true) {
  const normalized = normalizeServerUrl(base);
  if (!normalized) return { ok: false, message: "服务器地址无效。" };
  const body = new URLSearchParams({ username: String(username || "").trim(), password: String(password || ""), remember: remember ? "1" : "0" });
  try {
    const response = await fetch(`${normalized}/api/auth/login`, {
      method: "POST",
      redirect: "error",
      headers: {
        "Content-Type": "application/x-www-form-urlencoded",
        Origin: normalized,
        Referer: `${normalized}/login`,
      },
      body,
    });
    const data = response.headers.get("content-type")?.includes("application/json") ? await response.json() : {};
    if (!response.ok) return { ok: false, message: data.detail || `登录失败（${response.status}）。` };
    // Electron's bundled fetch exposes getSetCookie on some versions, while
    // other versions only expose the combined Set-Cookie header. Keep the
    // login session working across both packaged runtimes.
    const headerCookies = typeof response.headers.getSetCookie === "function"
      ? response.headers.getSetCookie()
      : [];
    const combinedCookie = response.headers.get("set-cookie");
    const setCookies = headerCookies.length
      ? headerCookies
      : (combinedCookie ? [combinedCookie] : []);
    for (const raw of setCookies) {
      const [pair, ...attributes] = raw.split(";");
      const separator = pair.indexOf("=");
      if (separator < 1) continue;
      const name = pair.slice(0, separator).trim();
      const value = pair.slice(separator + 1).trim();
      if (name !== "yunyu_session") continue;
      const maxAge = attributes.find((item) => /^\s*max-age=/i.test(item));
      await require("electron").session.defaultSession.cookies.set({
        url: normalized,
        name,
        value,
        path: "/",
        httpOnly: true,
        sameSite: "lax",
        secure: normalized.startsWith("https://"),
        expirationDate: maxAge ? Math.floor(Date.now() / 1000) + Number(maxAge.split("=")[1]) : undefined,
      });
    }
    // The next startup probe runs immediately after this IPC call. Flush the
    // session store first so the probe cannot observe a stale unauthenticated
    // cookie during a cold backend/client startup.
    await flushSessionCookies();
    saveLoginPreferences(app.getPath("userData"), normalized, username, remember);
    return { ok: true, serverUrl: normalized, auth: data };
  } catch (error) {
    return { ok: false, message: error?.message || "登录请求失败，请检查后端连接。" };
  }
}

async function probeCandidate(base) {
  try {
    const cookie = await sessionCookieHeader(base);
    const requestOptions = cookie ? { headers: { Cookie: cookie } } : {};
    // Authentication state and environment readiness are independent checks.
    // Run them together so a normal HTTPS startup waits for one round trip.
    const [authResult, startupResult] = await Promise.all([
      fetchJsonWithTimeout(`${base}/api/auth/status`, 3500, requestOptions),
      fetchJsonWithTimeout(`${base}/api/startup-check`, 12000, requestOptions),
    ]);
    if (!authResult.response.ok) {
      return { ok: false, serverUrl: base, status: authResult.response.status, message: `服务端返回 ${authResult.response.status}` };
    }
    if (!startupResult.response.ok) {
      return { ok: false, serverUrl: base, status: startupResult.response.status, message: `启动前检测返回 ${startupResult.response.status}` };
    }
    const startup = startupResult.data || {};
    selectedServerUrl = base;
    // Public unauthenticated startup-check deliberately returns only anonymous
    // health. A compact `{ok:true}` response proves the backend is reachable;
    // detailed environment checks are authenticated-only and are not required
    // before showing the login form.
    const authenticatedStartup = Boolean(startup.required_ok);
    const anonymousReady = startup.ok === true && startup.authenticated === false && !Array.isArray(startup.checks);
    if (!authenticatedStartup && !anonymousReady) {
      const failed = Array.isArray(startup.checks)
        ? startup.checks.filter((item) => item.required && item.status === "fail").map((item) => `${item.label}：${item.message}`).slice(0, 4)
        : [];
      return {
        ok: false,
        serverUrl: base,
        status: 200,
        auth: authResult.data,
        startup,
        message: failed.length ? `启动前检测未通过：${failed.join("；")}` : (startup.summary || "启动前检测未通过。"),
      };
    }
    const result = { ok: true, serverUrl: base, auth: authResult.data, startup, checkedAt: Date.now() };
    lastSuccessfulProbe = result;
    // Warm DNS, TCP and TLS before the authenticated user enters the remote
    // workbench without loading any user data.
    try {
      if (typeof session.defaultSession.preconnect === "function") {
        session.defaultSession.preconnect({ url: base, numSockets: 2 });
      }
    } catch {}
    return result;
  } catch {
    lastSuccessfulProbe = null;
    return { ok: false, serverUrl: base, status: 0, message: "连接不到已配置的服务端。请确认远程服务器地址、HTTPS 证书和服务状态。" };
  }
}

async function probeServer() {
  const candidates = getServerCandidates();
  const failures = [];
  for (const base of candidates) {
    const result = await probeCandidate(base);
    if (result.ok) {
      return { ...result, candidates };
    }
    failures.push(result);
  }
  const first = failures[0] || { serverUrl: candidates[0] || "" };
  return {
    ok: false,
    serverUrl: first.serverUrl,
    candidates,
    status: first.status || 0,
    message: candidates.length
      ? `没有连上服务端。请检查地址和网络；正式使用请填写远程服务器的 HTTPS 地址。`
      : "尚未配置服务端地址。请填写远程服务器的 HTTPS 域名；本机或局域网地址只用于开发和应急。",
  };
}

function updateCacheDir() {
  return path.join(app.getPath("userData"), "updates");
}

function emitUpdateProgress(webContents, payload) {
  if (webContents && !webContents.isDestroyed()) {
    webContents.send("client:update-progress", payload);
  }
}

async function downloadInstaller(update, webContents) {
  return downloadInstallerFile(update, {
    cacheDir: updateCacheDir(),
    webContents,
    allowInsecureLocal: localServerFallbackEnabled(),
    emit: emitUpdateProgress,
  });
}

function updateOutcome() {
  const state = readUpdateState(updateCacheDir());
  if (!state) return null;
  if (["installed", "complete"].includes(state.status) && state.targetVersion === app.getVersion()) {
    if (state.status !== "complete") saveUpdateState(updateCacheDir(), { ...state, status: "complete", confirmedVersion: app.getVersion() });
    return { status: "complete", message: "已成功更新到 v" + app.getVersion() + "。" };
  }
  if (["failed", "installed", "running"].includes(state.status)) {
    return { status: "failed", message: "上次更新未完成，当前客户端仍为 v" + app.getVersion() + "。请重新更新，或从官网下载完整安装包。", detail: String(state.message || "").slice(0, 500) };
  }
  return null;
}

async function runInstallerAndQuit(installerPath, update, webContents) {
  if (!app.isPackaged || process.platform !== "win32") return { ok: false, message: "请在已安装的 Windows 客户端中执行更新。" };
  await startUpdateRunner({ cacheDir: updateCacheDir(), installerPath, installDir: path.dirname(process.execPath), exePath: process.execPath, targetVersion: update.latest_version });
  emitUpdateProgress(webContents, { phase: "restart", percent: 100, message: "更新程序已就绪，正在关闭旧客户端；安装完成后会自动打开新版。" });
  setTimeout(() => app.quit(), 700);
  return { ok: true, message: "更新程序已启动，安装及版本校验完成后会自动打开新版。" };
}

function newerVersion(latest, current) {
  if (!/^\d+\.\d+\.\d+$/.test(String(latest || ""))) return false;
  const left = latest.split(".").map(Number), right = String(current).split(".").map(Number);
  for (let i = 0; i < 3; i++) { if (left[i] !== right[i]) return left[i] > (right[i] || 0); }
  return false;
}

async function remindAboutUpdate() {
  const testInterval = process.env.YUNYU_ELECTRON_TEST === "1" ? Number(process.env.YUNYU_TEST_UPDATE_INTERVAL_MS || 0) : 0;
  if (!app.isPackaged || !mainWindow || mainWindow.isDestroyed() || updateInProgress || updatePromptOpen) return;
  const currentUrl = mainWindow.webContents.getURL();
  if (!/^https?:/.test(currentUrl) || !isAllowedAppUrl(currentUrl)) return;
  const now = Date.now();
  if (now < updateSnoozeUntil || now - lastUpdateCheck < (testInterval || 5 * 60 * 1000)) return;
  lastUpdateCheck = now;
  const update = await checkUpdate();
  if (!update.ok || !update.update_available || !update.installer_ready || !mainWindow || mainWindow.isDestroyed()) return;
  updatePromptOpen = true;
  try {
    const result = await dialog.showMessageBox(mainWindow, { type: "info", title: "发现客户端更新", message: "发现新版本 v" + update.latest_version,
      detail: "当前版本 v" + app.getVersion() + "。更新将安装到原位置，完成后自动重新打开。请先保存正在编辑的内容。\n\n" + (update.changelog?.items || []).slice(0, 4).join("\n"),
      buttons: ["立即更新", "稍后提醒"], defaultId: 0, cancelId: 1, noLink: true });
    if (result.response === 0) { startRequestedUpdate = true; await openStartPage(); }
    else updateSnoozeUntil = Date.now() + 4 * 60 * 60 * 1000;
  } catch { /* Closing the app while prompting must not fail the session. */ }
  finally { updatePromptOpen = false; }
}

async function resolveServerForAction() {
  if (selectedServerUrl) return selectedServerUrl;
  const probe = await probeServer();
  return probe.ok ? probe.serverUrl : (getServerCandidates()[0] || "");
}

async function checkUpdate() {
  const base = await resolveServerForAction();
  if (!base) return { ok: false, serverUrl: "", message: "请先填写远程服务器的 HTTPS 地址，再检查客户端更新。" };
  const currentVersion = app.getVersion();
  try {
    const { response, data } = await fetchJsonWithTimeout(
      `${base}/api/desktop-client/update?current=${encodeURIComponent(currentVersion)}`
    );
    if (!response.ok) return { ok: false, serverUrl: base, message: `更新服务返回 ${response.status}` };
    const payload = data || {};
    if (typeof payload.download_url === "string") {
      payload.download_url = sameOriginServerUrl(base, payload.download_url, localServerFallbackEnabled());
      if (!payload.download_url) {
        return { ok: false, serverUrl: base, message: "更新包下载地址必须与当前服务器同源。" };
      }
    }
    return { ...payload, ok: true, serverUrl: base, current_version: currentVersion, update_available: newerVersion(payload.latest_version, currentVersion) };
  } catch {
    return { ok: false, serverUrl: base, message: "暂时无法检查桌面端更新，请确认已配置的服务端可访问。" };
  }
}

async function installUpdate(event) {
  const webContents = event.sender;
  if (updateInProgress) {
    return { ok: false, message: "更新已经在执行中，请不要重复点击。" };
  }
  updateInProgress = true;
  try {
    const update = await checkUpdate();
    if (!update.ok) {
      updateInProgress = false;
      return update;
    }
    if (!update.update_available) {
      updateInProgress = false;
      return { ok: false, message: `当前已是最新版本 v${update.current_version || update.latest_version || app.getVersion()}。` };
    }
    if (!update.download_url || !update.installer_ready) {
      updateInProgress = false;
      return { ok: false, message: "主电脑还没有准备好新版安装包，请先在主电脑完成桌面客户端打包。" };
    }
    if (!/^[a-f0-9]{64}$/i.test(String(update.sha256 || ""))) throw new Error("更新包缺少有效的完整性校验信息，已停止安装。");
    const installerPath = await downloadInstaller(update, webContents);
    const result = await runInstallerAndQuit(installerPath, update, webContents);
    if (!result.ok) updateInProgress = false;
    return result;
  } catch (error) {
    updateInProgress = false;
    const message = error && error.message ? error.message : "自动更新失败。";
    emitUpdateProgress(webContents, { phase: "error", percent: 0, message });
    return { ok: false, message };
  }
}

function startFileUrl() {
  return pathToFileURL(path.join(__dirname, "renderer", "start.html")).href;
}

function offlineFileUrl() {
  return pathToFileURL(path.join(__dirname, "renderer", "offline.html")).href;
}

async function openStartPage() {
  if (mainWindow) await mainWindow.loadURL(startFileUrl());
}

function isAllowedAppUrl(url) {
  if (url === startFileUrl() || url === offlineFileUrl()) return true;
  try {
    const target = new URL(url);
    const selected = normalizeServerUrl(selectedServerUrl);
    return Boolean(selected) && target.origin === new URL(selected).origin;
  } catch {
    return false;
  }
}

function rendererUrl(event) {
  return String(event?.senderFrame?.url || event?.sender?.getURL?.() || "");
}

function isStartupRendererEvent(event) {
  const url = rendererUrl(event);
  return url === startFileUrl() || url === offlineFileUrl();
}

function isWorkbenchRendererEvent(event) {
  try {
    const selected = normalizeServerUrl(selectedServerUrl);
    return Boolean(selected) && new URL(rendererUrl(event)).origin === new URL(selected).origin;
  } catch {
    return false;
  }
}

function requireStartupRenderer(event) {
  if (!isStartupRendererEvent(event)) {
    throw new Error("This desktop action is only available from the local startup page.");
  }
}

function requireWorkbenchRenderer(event) {
  if (!isWorkbenchRendererEvent(event)) {
    throw new Error("This publishing action is only available from the connected workbench.");
  }
}

function createWindow() {
  const workArea = screen.getPrimaryDisplay().workAreaSize;
  const width = Math.min(1320, workArea.width);
  const height = Math.min(920, workArea.height);
  mainWindow = new BrowserWindow({
    width,
    height,
    minWidth: Math.min(960, width),
    minHeight: Math.min(680, height),
    center: true,
    title: "云屿短视频工厂",
    backgroundColor: "#f3f5f3",
    show: false,
    autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });

  // The desktop shell must remain inside the workbench. Platform access is
  // handled by the separately constrained account browser, never by handing
  // arbitrary renderer navigation to the system browser.
  mainWindow.webContents.setWindowOpenHandler(() => ({ action: "deny" }));

  mainWindow.webContents.on("will-navigate", (event, url) => {
    if (isAllowedAppUrl(url)) return;
    event.preventDefault();
  });

  mainWindow.once("ready-to-show", () => {
    if (mainWindow && !mainWindow.isDestroyed()) mainWindow.show();
  });

  mainWindow.webContents.on("did-fail-load", (_event, errorCode, _errorDescription, validatedUrl, isMainFrame) => {
    if (!isMainFrame || errorCode === -3 || validatedUrl === offlineFileUrl() || validatedUrl === startFileUrl()) return;
    if (!mainWindow || mainWindow.isDestroyed()) return;
    mainWindow.loadURL(offlineFileUrl()).catch(() => undefined);
  });

  mainWindow.on("closed", () => {
    mainWindow = null;
  });

  mainWindow.on("focus", () => { void remindAboutUpdate(); });
  mainWindow.webContents.on("did-finish-load", () => { void remindAboutUpdate(); });
  openStartPage();
}

ipcMain.handle("client:get-config", (event) => {
  requireStartupRenderer(event);
  return {
    serverUrl: selectedServerUrl || getServerCandidates()[0] || "",
    customServerUrl: normalizeServerUrl(readServerConfigFile(userServerConfigPath())[0]),
    localServerUrl: LOCAL_SERVER_URL,
    allowLocalServerStart: localServerFallbackEnabled(),
    loginPreferences: readLoginPreferences(app.getPath("userData"), selectedServerUrl || getServerCandidates()[0] || DEFAULT_PUBLIC_SERVER_URL),
    configPath: userServerConfigPath(),
    candidates: getServerCandidates(),
    clientVersion: app.getVersion(),
    updateOutcome: updateOutcome(),
    startUpdate: (() => { const requested = startRequestedUpdate; startRequestedUpdate = false; return requested; })(),
  };
});

ipcMain.handle("client:save-server-url", async (event, value) => {
  requireStartupRenderer(event);
  return saveServerUrl(value);
});
ipcMain.handle("client:reset-server-url", async (event) => {
  requireStartupRenderer(event);
  return resetServerUrl();
});

ipcMain.handle("client:probe-server", async (event) => {
  requireStartupRenderer(event);
  return probeServer();
});
ipcMain.handle("client:start-backend", async (event) => {
  requireStartupRenderer(event);
  if (!localServerFallbackEnabled()) {
    return {
      ok: false,
      message: "本机服务启动仅用于开发或应急。正式使用请填写远程服务器的 HTTPS 地址。",
      candidates: getServerCandidates(),
    };
  }
  return startLocalBackend();
});
ipcMain.handle("client:login-server", async (event, payload = {}) => {
  requireStartupRenderer(event);
  const base = selectedServerUrl || getServerCandidates()[0] || "";
  if (!base) return { ok: false, message: "请先填写远程服务器的 HTTPS 地址。" };
  const result = await loginServer(base, payload.username, payload.password, payload.remember !== false);
  if (result.ok) {
    selectedServerUrl = result.serverUrl;
    if (lastSuccessfulProbe && lastSuccessfulProbe.serverUrl === result.serverUrl) {
      lastSuccessfulProbe = { ...lastSuccessfulProbe, auth: result.auth, checkedAt: Date.now() };
    }
  }
  return result;
});

ipcMain.handle("client:open-server", async (event) => {
  requireStartupRenderer(event);
  let probe = lastSuccessfulProbe
    && lastSuccessfulProbe.ok
    && Date.now() - Number(lastSuccessfulProbe.checkedAt || 0) < 45000
    ? lastSuccessfulProbe
    : await probeServer();
  if (!probe.ok) probe = await startLocalBackend();
  if (!probe.ok) return probe;
  if (mainWindow) {
    try {
      await mainWindow.loadURL(new URL("/app", probe.serverUrl).toString());
    } catch (error) {
      await mainWindow.loadURL(startFileUrl()).catch(() => undefined);
      return {
        ok: false,
        serverUrl: probe.serverUrl,
        message: `工作台页面加载失败：${error?.message || "请检查网络后重试。"}`,
      };
    }
  }
  return probe;
});

ipcMain.handle("client:check-update", async (event) => {
  requireStartupRenderer(event);
  return checkUpdate();
});
ipcMain.handle("client:install-update", async (event) => {
  requireStartupRenderer(event);
  return installUpdate(event);
});

ipcMain.handle("client:account-browser-status", async (event, accountIds = [], operatingAccountId = "") => {
  requireWorkbenchRenderer(event);
  return accountBrowserStatus(accountIds, operatingAccountId);
});
ipcMain.handle("client:open-account-browser", async (event, payload = {}) => {
  requireWorkbenchRenderer(event);
  return openAccountBrowser(payload);
});
ipcMain.handle("client:test-account-browser-proxy", async (event, payload = {}) => {
  requireWorkbenchRenderer(event);
  return testAccountBrowserProxy(payload);
});
ipcMain.handle("client:clear-account-browser-data", async (event, payload = {}) => {
  requireWorkbenchRenderer(event);
  return clearAccountBrowserData(payload);
});
ipcMain.handle("client:audit-account-environment", async (event, payload = {}) => {
  requireWorkbenchRenderer(event);
  return auditAccountEnvironment(payload);
});

app.on("login", (event, webContents, _details, authInfo, callback) => {
  if (!authInfo.isProxy) return;
  const scope = accountBrowserScopeForWebContents(webContents);
  if (!scope) return;
  const profile = loadAccountBrowserProfiles()[`v2:${scope}`] || {};
  const password = decryptLocalSecret(profile.proxyPasswordEncrypted);
  if (!profile.proxyUsername || !password) return;
  event.preventDefault();
  callback(profile.proxyUsername, password);
});

if (hasSingleInstanceLock) {
  let cookiesFlushedForQuit = false;
  app.on("before-quit", (event) => {
    if (cookiesFlushedForQuit) return;
    event.preventDefault();
    cookiesFlushedForQuit = true;
    flushSessionCookies().catch(() => undefined).finally(() => app.quit());
  });
  app.whenReady().then(() => {
    createWindow();
    const testInterval = process.env.YUNYU_ELECTRON_TEST === "1" ? Number(process.env.YUNYU_TEST_UPDATE_INTERVAL_MS || 0) : 0;
    const timer = setInterval(() => { void remindAboutUpdate(); }, testInterval >= 500 ? testInterval : 30 * 60 * 1000);
    timer.unref();
  });

  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });

  app.on("window-all-closed", () => {
    if (process.platform !== "darwin") app.quit();
  });
}
