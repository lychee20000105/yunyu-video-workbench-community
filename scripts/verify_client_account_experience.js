const assert = require("assert/strict");
const fs = require("fs");
const net = require("net");
const path = require("path");
const crypto = require("crypto");
const { spawn } = require("child_process");
const { chromium, _electron: electron } = require("playwright");
const { publishingAccess } = require("../desktop-app/publishing-access");
const { readLoginPreferences, saveLoginPreferences } = require("../desktop-app/login-preferences");

const ROOT = path.resolve(__dirname, "..");
const VERSION = require("../package.json").version;
let BASE = process.env.YUNYU_EXPERIENCE_TEST_URL || "";
const RUN = Date.now().toString();
const TMP = path.join(ROOT, "tmp", "client-account-experience-" + RUN);
const OUTPUT = path.join(ROOT, "output", "playwright", "client-account-experience-" + RUN);
const PROFILE = path.join(TMP, "electron-profile");
const PASSWORD = crypto.randomBytes(24).toString("hex");
const USERNAME = "experience-user";
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const env = {
  ...process.env,
  PYTHONPATH: path.join(ROOT, "src"),
  YUNYU_PUBLIC_MODE: "1", YUNYU_SESSION_SECRET: crypto.randomBytes(32).toString("hex"),
  YUNYU_ADMIN_USERNAME: "experience-admin", YUNYU_ADMIN_PASSWORD: PASSWORD,
  YUNYU_ADMIN_API_TOKEN: "", YUNYU_SESSION_COOKIE_SECURE: "0",
  YUNYU_TRUSTED_HOSTS: "127.0.0.1,localhost,testserver",
  YUNYU_ALLOW_LOCAL_SERVER_OPEN: "1", YUNYU_ALLOW_LOCAL_SERVER_START: "1",
  YUNYU_SERVER_URL: BASE, YUNYU_ELECTRON_TEST: "1", YUNYU_ELECTRON_TEST_USER_DATA: PROFILE,
  YUNYU_USERS_PATH: path.join(TMP, "users.json"), YUNYU_CREDITS_PATH: path.join(TMP, "credits.json"),
  YUNYU_REVOKED_SESSIONS_PATH: path.join(TMP, "revoked.json"), YUNYU_PROJECTS_PATH: path.join(TMP, "projects.json"),
  YUNYU_PUBLISHING_PATH: path.join(TMP, "publishing.json"), YUNYU_PUBLISHING_DB_PATH: path.join(TMP, "publishing.db"),
  YUNYU_AGENT_DB_PATH: path.join(TMP, "agent.db"), YUNYU_LIBRARY_ROOT: path.join(TMP, "library"),
};
delete env.ELECTRON_RUN_AS_NODE;

async function freeApiPort() {
  for (let port = 8890; port <= 8998; port += 1) {
    const available = await new Promise((resolve) => {
      const server = net.createServer();
      server.once("error", () => resolve(false));
      server.listen(port, "127.0.0.1", () => server.close(() => resolve(true)));
    });
    if (available) return port;
  }
  throw new Error("No free verification port in 8890-8998");
}

async function ready(proc) {
  for (let i = 0; i < 120; i++) {
    if (proc.exitCode !== null) throw new Error("Isolated backend exited: " + proc.exitCode);
    try { if ((await fetch(BASE + "/api/ping")).ok) return; } catch {}
    await delay(250);
  }
  throw new Error("Isolated backend startup timed out");
}
async function launch() {
  const app = await electron.launch({
    executablePath: process.env.YUNYU_EXPERIENCE_TEST_EXE || path.join(ROOT, "node_modules", "electron", "dist", "electron.exe"),
    args: process.env.YUNYU_EXPERIENCE_TEST_EXE ? [] : [ROOT], cwd: ROOT, env, timeout: 45000,
  });
  const page = await app.firstWindow();
  await app.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows().forEach((win) => win.showInactive()));
  await page.addInitScript((version) => { try { localStorage.setItem("yunyu-announcement-" + version, "seen"); } catch {} }, VERSION);
  return { app, page };
}
async function main() {
  if (!BASE) BASE = "http://127.0.0.1:" + await freeApiPort();
  env.YUNYU_ALLOWED_ORIGINS = BASE;
  env.YUNYU_SERVER_URL = BASE;
  fs.mkdirSync(TMP, { recursive: true }); fs.mkdirSync(OUTPUT, { recursive: true });
  const startBackend = () => spawn(process.env.YUNYU_TEST_PYTHON || "python", ["-X", "utf8", "-m", "uvicorn", "yunyu_shortvideo_factory.app:app", "--host", "127.0.0.1", "--port", new URL(BASE).port], { cwd: ROOT, env, windowsHide: true, stdio: ["ignore", "pipe", "pipe"] });
  let log = "";
  const capture = (proc) => { proc.stdout.on("data", (data) => { log = (log + data).slice(-5000); }); proc.stderr.on("data", (data) => { log = (log + data).slice(-5000); }); return proc; };
  let server = capture(startBackend());
  let shell; let browser;
  try {
    await ready(server);
    const startup = await (await fetch(BASE + "/api/startup-check")).json();
    assert(startup.required_ok, JSON.stringify(startup));
    const bootstrap = await fetch(BASE + "/api/auth/login", { method: "POST", headers: { Origin: BASE, "Content-Type": "application/x-www-form-urlencoded" }, body: new URLSearchParams({ username: "experience-admin", password: PASSWORD }) });
    assert.equal(bootstrap.status, 200);
    const adminAuth = await bootstrap.json();
    assert(adminAuth.expires_at - Date.now() / 1000 <= 43200);
    const created = await fetch(BASE + "/api/users", { method: "POST", headers: { Origin: BASE, "Content-Type": "application/json", "X-Yunyu-CSRF": adminAuth.csrf_token, Cookie: bootstrap.headers.get("set-cookie").split(";")[0] }, body: JSON.stringify({ username: USERNAME, phone: "13800000009", password: PASSWORD, display_name: "体验验收账号", role: "user" }) });
    assert.equal(created.status, 200, await created.text());
    console.log("Backend ready; checking ordinary-user login and 30-day session");
    shell = await launch();
    const page = shell.page;
    const updateDialog = page.getByRole("dialog", { name: "服务器与更新", exact: true });
    try {
      await updateDialog.waitFor({ state: "visible", timeout: 5000 });
      await page.locator("#settingsModal button[data-close=settingsModal]").first().click();
      await updateDialog.waitFor({ state: "hidden" });
    } catch {}
    await page.locator("#loginBtn:not(:disabled)").waitFor();
    await page.locator("#loginUsername").fill(USERNAME);
    await page.locator("#loginPassword").fill(PASSWORD);
    await page.locator("#rememberLogin").check();
    await page.locator("#loginBtn").click();
    const workspace = page.locator(".app-shell");
    const continueToWorkspace = page.locator("#openBtn:not([disabled])");
    for (let attempt = 0; attempt < 120 && !(await workspace.isVisible().catch(() => false)); attempt++) {
      if (await continueToWorkspace.isVisible().catch(() => false)) {
        await continueToWorkspace.evaluate((button) => button.click());
        break;
      }
      else await page.waitForTimeout(250);
    }
    await workspace.waitFor({ timeout: 30000 });
    if (await page.getByRole("button", { name: "知道了", exact: true }).count()) await page.getByRole("button", { name: "知道了", exact: true }).click();
    assert.equal(await page.locator(".sidebar-download").count(), 0);
    assert.equal(await page.evaluate(() => typeof window.YunyuClient.saveServerUrl), "undefined");
    const cookies = await shell.app.evaluate(async ({ session }) => session.defaultSession.cookies.get({ name: "yunyu_session" }));
    assert.equal(cookies.length, 1); assert.equal(cookies[0].httpOnly, true);
    assert(cookies[0].expirationDate - Date.now() / 1000 > 29 * 86400);
    await shell.app.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows().forEach((win) => win.showInactive()));
    await page.screenshot({ path: path.join(OUTPUT, "desktop-empty.png"), timeout: 10000 });
    await page.locator(".messages").getByRole("button", { name: "创建运营账号", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "新建运营账号", exact: true });
    const accountNameInput = dialog.locator("input").first();
    await accountNameInput.click();
    await accountNameInput.pressSequentially("统一内容测试品牌", { delay: 25 });
    assert.equal(await accountNameInput.inputValue(), "统一内容测试品牌", "连续输入后账号名称不完整");
    assert.equal(await accountNameInput.evaluate((element) => element === document.activeElement), true, "连续输入过程中输入框失去焦点");
    await dialog.getByRole("button", { name: "创建运营账号", exact: true }).click();
    await page.getByRole("region", { name: "平台账号绑定" }).waitFor({ timeout: 15000 });
    for (const label of ["抖音", "小红书", "快手", "视频号"]) {
      await page.getByRole("button", { name: "绑定" + label, exact: true }).click();
      const modal = page.getByRole("dialog", { name: "添加平台账号", exact: true });
      await modal.getByRole("button", { name: "保存平台账号", exact: true }).click();
      await modal.waitFor({ state: "hidden" });
    }
    const state = await page.evaluate(async () => {
      const operating = await (await fetch("/api/accounts")).json();
      const accountId = operating.items[0].id;
      const publishing = await (await fetch("/api/publishing/accounts?account_id=" + accountId)).json();
      return { accountId, publishing };
    });
    assert.equal(state.publishing.accounts.length, 4);
    assert.equal(new Set(state.publishing.accounts.map((account) => account.operating_account_id)).size, 1);
    const profiles = await page.evaluate(async ({ ids, operating }) => window.YunyuClient.accountBrowserStatus(ids, operating), { ids: state.publishing.accounts.map((account) => account.id), operating: state.accountId });
    assert.equal(profiles.profiles.length, 4);
    const rejected = await page.evaluate(async ({ id, operating }) => window.YunyuClient.accountBrowserStatus([id], operating), { id: state.publishing.accounts[0].id, operating: "other-operating-account" });
    assert.equal(rejected.profiles.length, 0);
    await page.getByPlaceholder("例如：比巴客周末新品口播").fill("同一份内容四平台草稿");
    await page.getByPlaceholder("粘贴或从智能创作带入").fill("同一份真实内容，分别在四个平台人工确认发布。");
    await page.getByRole("button", { name: "下一步", exact: true }).click();
    await page.getByRole("button", { name: "选择全部已添加账号", exact: true }).click();
    assert.equal(await page.locator(".account-choice input:checked").count(), 4);
    await page.getByRole("button", { name: "下一步", exact: true }).click();
    await page.getByRole("button", { name: "保存为待发布", exact: true }).click();
    await page.waitForFunction(async (id) => (await (await fetch("/api/publishing/jobs?account_id=" + id)).json()).jobs?.length === 1, state.accountId);
    const saved = await page.evaluate(async (id) => (await (await fetch("/api/publishing/jobs?account_id=" + id)).json()), state.accountId);
    assert.equal(saved.jobs[0].account_ids.length, 4);
    await page.locator(".publishing-page").evaluate((element) => element.scrollTop = 0);
    await page.waitForTimeout(200);
    await page.screenshot({ path: path.join(OUTPUT, "desktop-platforms.png") });
    console.log("Named operating account + 4 platform records + 4-target content passed");
    const cookie = cookies[0].name + "=" + cookies[0].value;
    await shell.app.close(); shell = null;
    assert.equal(readLoginPreferences(PROFILE, BASE).username, USERNAME);
    assert(!fs.readFileSync(path.join(PROFILE, "login-preferences.json"), "utf8").includes(PASSWORD));
    await new Promise((resolve) => { server.once("exit", resolve); server.kill(); });
    server = capture(startBackend());
    await ready(server);
    shell = await launch();
    await shell.page.locator(".app-shell").waitFor({ timeout: 30000 });
    assert.equal(await shell.page.locator(".sidebar-download").count(), 0);
    console.log("Desktop and backend restarted: persisted cookie auto-entered workspace");
    browser = await chromium.launch({ headless: true });
    const adminLogin = await fetch(BASE + "/api/auth/login", {
      method: "POST",
      headers: { Origin: BASE, "Content-Type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({ username: "experience-admin", password: PASSWORD }),
    });
    assert.equal(adminLogin.status, 200);
    const adminSession = await adminLogin.json();
    const adminCookie = adminLogin.headers.get("set-cookie").split(";")[0];
    const adminContext = await browser.newContext({ viewport: { width: 1280, height: 900 } });
    await adminContext.addCookies([{ name: "yunyu_session", value: adminCookie.split("=").slice(1).join("="), url: BASE }]);
    await adminContext.addInitScript((version) => localStorage.setItem("yunyu-announcement-" + version, "seen"), VERSION);
    const adminPage = await adminContext.newPage();
    const adminErrors = [];
    adminPage.on("pageerror", (error) => adminErrors.push(error.message));
    await adminPage.goto(BASE + "/app");
    await adminPage.locator(".app-shell").waitFor();
    await adminPage.getByRole("button", { name: "新建运营账号", exact: true }).click();
    const projectDialog = adminPage.getByRole("dialog", { name: "新建运营账号", exact: true });
    await projectDialog.getByRole("button", { name: "管理项目", exact: true }).click();
    await projectDialog.getByRole("button", { name: "新增项目", exact: true }).click();
    await projectDialog.getByLabel("新项目名称").fill("项目管理验收");
    await projectDialog.getByRole("button", { name: "添加", exact: true }).click();
    const projectSelect = projectDialog.getByRole("combobox", { name: "所属商家项目", exact: true });
    await projectSelect.locator("option", { hasText: "项目管理验收" }).waitFor({ state: "attached" });
    assert.equal(await projectSelect.evaluate((select) => select.options[select.selectedIndex]?.textContent), "项目管理验收");
    await projectDialog.getByRole("button", { name: "编辑项目管理验收", exact: true }).click();
    const renameInput = projectDialog.getByLabel("重命名项目管理验收");
    await renameInput.fill("项目管理验收已改名");
    await projectDialog.getByRole("button", { name: "保存项目名称", exact: true }).click();
    await projectSelect.locator("option", { hasText: "项目管理验收已改名" }).waitFor({ state: "attached" });
    assert.equal(await projectSelect.evaluate((select) => select.options[select.selectedIndex]?.textContent), "项目管理验收已改名");
    await projectDialog.getByRole("button", { name: "删除项目管理验收已改名", exact: true }).click();
    await projectDialog.getByRole("button", { name: "确认删除", exact: true }).click();
    await projectDialog.getByRole("alert").waitFor({ state: "detached" });
    assert.equal(await projectSelect.locator("option", { hasText: "项目管理验收已改名" }).count(), 0);
    await adminPage.screenshot({ path: path.join(OUTPUT, "admin-project-management.png") });
    await projectDialog.getByRole("button", { name: "取消", exact: true }).click();
    await adminPage.getByRole("button", { name: "设置", exact: true }).click();
    await adminPage.getByRole("button", { name: "素材项目", exact: true }).click();
    await adminPage.locator(".project-grid-v130").waitFor();
    assert.equal(await adminPage.getByRole("button", { name: "编辑云屿摄影", exact: true }).count(), 1);
    assert.equal(await adminPage.getByRole("button", { name: "删除云屿摄影", exact: true }).isDisabled(), true);
    await adminPage.screenshot({ path: path.join(OUTPUT, "admin-project-settings.png") });
    await adminPage.setViewportSize({ width: 390, height: 844 });
    await adminPage.waitForTimeout(250);
    const mobileSettingsWidth = await adminPage.evaluate(() => document.documentElement.scrollWidth);
    assert(mobileSettingsWidth <= 391, "移动端素材项目页出现横向溢出");
    await adminPage.locator(".mobile-menu").click();
    await adminPage.getByRole("button", { name: "新建运营账号", exact: true }).click();
    const mobileProjectDialog = adminPage.getByRole("dialog", { name: "新建运营账号", exact: true });
    await mobileProjectDialog.getByRole("button", { name: "管理项目", exact: true }).click();
    const mobileDialogRect = await mobileProjectDialog.boundingBox();
    assert(mobileDialogRect.x >= 0 && mobileDialogRect.x + mobileDialogRect.width <= 391);
    assert.equal(await adminPage.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), true);
    await adminPage.screenshot({ path: path.join(OUTPUT, "admin-project-management-mobile.png") });
    assert.deepEqual(adminErrors, []);
    await adminContext.close();
    console.log("Admin project create, rename, and unused-project deletion passed");
    const context = await browser.newContext();
    await context.addCookies([{ name: "yunyu_session", value: cookies[0].value, url: BASE }]);
    await context.addInitScript((version) => localStorage.setItem("yunyu-announcement-" + version, "seen"), VERSION);
    const bootPage = await context.newPage();
    const bootstrapRequests = [];
    bootPage.on("request", (request) => {
      if (new URL(request.url()).pathname === "/api/workbench-bootstrap") bootstrapRequests.push(request.url());
    });
    await bootPage.route("**/web/assets/app.js", async (route) => {
      await delay(1200);
      await route.continue();
    });
    const bootNavigation = bootPage.goto(BASE + "/app", { waitUntil: "domcontentloaded" });
    const bootPanel = bootPage.locator("#app-boot");
    await bootPanel.waitFor({ state: "visible", timeout: 5000 });
    assert((await bootPanel.locator("#boot-title").textContent()).includes("正在"));
    assert.equal(await bootPanel.evaluate((element) => getComputedStyle(element).backgroundColor), "rgb(243, 245, 243)");
    await bootPage.screenshot({ path: path.join(OUTPUT, "web-boot-splash.png") });
    await bootNavigation;
    await bootPage.locator(".app-shell").waitFor({ timeout: 30000 });
    await bootPanel.waitFor({ state: "detached", timeout: 5000 });
    assert.equal(bootstrapRequests.length, 1);
    await bootPage.close();
    const web = await context.newPage();
    const errors = []; web.on("pageerror", (error) => errors.push(error.message));
    for (const viewport of [{ width: 1295, height: 900 }, { width: 1100, height: 720 }, { width: 390, height: 844 }]) {
      await web.setViewportSize(viewport);
      await web.goto(BASE + "/app"); await web.locator(".app-shell").waitFor();
      if (viewport.width > 960) {
        assert.equal(await web.locator(".sidebar-download").count(), 1);
        const toggle = web.getByRole("button", { name: "查看结果", exact: true });
        if (await toggle.count()) await toggle.click();
      } else {
        await web.locator(".mobile-menu").click();
        await web.getByRole("button", { name: "新建运营账号", exact: true }).click();
        const modal = web.getByRole("dialog", { name: "新建运营账号", exact: true });
        await modal.waitFor();
        const rect = await modal.boundingBox(); assert(rect.x >= 0 && rect.x + rect.width <= viewport.width + 1);
        await web.waitForTimeout(350);
        await web.screenshot({ path: path.join(OUTPUT, "mobile-create-modal.png") });
        await modal.getByRole("button", { name: "取消", exact: true }).click();
        await web.locator(".mobile-close").click();
        await web.locator(".drawer-shade").waitFor({ state: "detached" });
      }
      await web.waitForTimeout(350);
      await web.screenshot({ path: path.join(OUTPUT, "layout-" + viewport.width + ".png") });
      const layout = await web.evaluate(() => ({ width: innerWidth, docWidth: document.documentElement.scrollWidth, panels: [...document.querySelectorAll(".conversation, .artifact-panel")].map((el) => ({ left: el.getBoundingClientRect().left, right: el.getBoundingClientRect().right })) }));
      assert(layout.docWidth <= layout.width + 1, JSON.stringify(layout));
      assert(layout.panels.every((rect) => rect.left >= 0 && rect.right <= layout.width + 1), JSON.stringify(layout));
      await web.screenshot({ path: path.join(OUTPUT, "layout-" + viewport.width + ".png") });
    }
    assert.deepEqual(errors, []);
    const viewer = await publishingAccess(BASE, state.accountId, {}, async () => ({ response: { ok: true }, data: { publishing_role: "viewer", accounts: state.publishing.accounts } }));
    assert.equal(viewer.ok, false);
    await shell.page.evaluate(async () => {
      const auth = await (await fetch("/api/auth/status")).json();
      await fetch("/api/auth/logout", { method: "POST", headers: { "Content-Type": "application/json", "X-Yunyu-CSRF": auth.csrf_token }, body: "{}" });
    });
    await shell.app.close(); shell = await launch();
    await shell.page.locator("#loginForm").waitFor();
    assert.equal(await shell.page.locator("#loginUsername").inputValue(), USERNAME);
    assert.equal(await shell.page.locator("#loginPassword").inputValue(), "");
    const revoked = await fetch(BASE + "/api/accounts", { headers: { Cookie: cookie } });
    assert.equal(revoked.status, 401);
    await web.goto(BASE + "/login");
    await web.locator("#username").fill("missing-experience-user");
    await web.locator("#password").fill("deliberately-wrong-password");
    await web.getByRole("button", { name: "登录", exact: true }).click();
    await web.getByRole("alert").waitFor();
    assert.equal(await web.locator("#username").inputValue(), "missing-experience-user");
    assert((await web.getByRole("alert").textContent()).includes("密码错误"));
    const prefsRoot = path.join(TMP, "preferences-opt-out");
    saveLoginPreferences(prefsRoot, BASE, USERNAME, true);
    assert.equal(readLoginPreferences(prefsRoot, "https://other.example.test").username, "");
    saveLoginPreferences(prefsRoot, BASE, USERNAME, false);
    assert.deepEqual(readLoginPreferences(prefsRoot, BASE), { username: "", remember: false });
    console.log(JSON.stringify({ ok: true, version: VERSION, checks: ["30-day opt-in cookie", "desktop and backend restart", "static startup splash", "single bootstrap request", "continuous account-name input", "admin project create", "admin project rename", "unused project deletion", "visible login errors", "remember opt-out", "logout revocation", "last username", "no plaintext password", "four platform records", "four-target content", "wrong-account rejection", "viewer rejection", "web download preserved", "mobile modal", "3 viewport layouts"], output: OUTPUT }));
  } catch (error) { console.error(log.replaceAll(PASSWORD, "[REDACTED]")); throw error; }
  finally { if (browser) await browser.close(); if (shell) await shell.app.close().catch(() => undefined); server.kill(); }
}
main().catch((error) => { console.error(error); process.exitCode = 1; });
