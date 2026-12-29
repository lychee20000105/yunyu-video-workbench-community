const fs = require("fs");
const path = require("path");
const { pathToFileURL } = require("url");
const { chromium } = require("playwright");

const ROOT = path.resolve(__dirname, "..");
const START_URL = pathToFileURL(path.join(ROOT, "desktop-app", "renderer", "start.html")).href;
const PACKAGE_VERSION = JSON.parse(fs.readFileSync(path.join(ROOT, "package.json"), "utf8")).version;
const OUTPUT = path.join(ROOT, "output", "playwright", `startup-v${PACKAGE_VERSION}`);

const CHECKS = [
  ["backend", "后端服务", "pass", true], ["accounts", "账号体系", "pass", true],
  ["projects", "项目资料库", "pass", true], ["materials", "素材库目录", "pass", true],
  ["music", "音乐库目录", "pass", true], ["output", "过程输出目录", "pass", true],
  ["library", "成片库目录", "pass", true], ["ffmpeg", "FFmpeg", "pass", true],
  ["python", "Python 运行环境", "pass", false], ["node", "Node / 打包工具", "pass", false],
  ["git", "Git", "pass", false], ["voice", "本地声音克隆", "warn", false],
].map(([key, label, status, required]) => ({ key, label, status, required, message: status === "pass" ? "可用" : "未配置时仍可使用云端配音" }));

async function installClientStub(page) {
  await page.addInitScript(({ checks }) => {
    let loggedIn = false;
    window.__startupOpenCount = 0;
    const response = () => ({
      ok: true,
      serverUrl: "http://127.0.0.1:8877",
      startup: { checks },
      auth: loggedIn
        ? { authenticated: true, public_mode: true, user: { username: "admin", display_name: "本机管理员" } }
        : { authenticated: false, public_mode: true, user: null },
    });
    window.YunyuClient = {
      getConfig: async () => ({ serverUrl: "http://127.0.0.1:8877", customServerUrl: "" }),
      probeServer: async () => response(),
      startBackend: async () => response(),
      loginServer: async ({ username, password }) => { loggedIn = Boolean(username && password); return loggedIn ? response() : { ok: false, message: "账号或密码错误" }; },
      openServer: async () => { window.__startupOpenCount += 1; return { ok: true }; },
      saveServerUrl: async (value) => ({ ok: true, serverUrl: value }),
      resetServerUrl: async () => ({ ok: true, serverUrl: "http://127.0.0.1:8877" }),
      checkUpdate: async () => ({ ok: true, update_available: false, current_version: "1.3.1", latest_version: "1.3.1", changelog: { items: ["四步生产工作台", "模板与设置能力补全"] } }),
      installUpdate: async () => ({ ok: true }),
      onUpdateProgress: () => undefined,
    };
  }, { checks: CHECKS });
}

async function audit(browser, viewport) {
  const page = await browser.newPage({ viewport });
  await installClientStub(page);
  await page.goto(START_URL, { waitUntil: "domcontentloaded" });
  await page.getByText("通过 11/12 项检测", { exact: true }).waitFor();
  if (await page.locator('[data-od-id="desktop-announcement-panel"]').count()) throw new Error("Startup page still contains announcements");
  if (await page.getByRole("heading", { name: "登录云屿工作台", exact: true }).count() !== 1) throw new Error("Login is not the startup primary task");
  const layout = await page.evaluate(() => ({
    widthFits: document.documentElement.scrollWidth <= innerWidth + 1,
    controlsFit: [...document.querySelectorAll("button,input")].filter((element) => {
      const rect = element.getBoundingClientRect();
      return rect.width > 0 && rect.height > 0;
    }).every((element) => element.scrollWidth <= element.clientWidth + 2 && element.scrollHeight <= element.clientHeight + 2),
  }));
  if (!layout.widthFits || !layout.controlsFit) throw new Error(`${viewport.width}x${viewport.height} startup layout failed`);
  await page.screenshot({ path: path.join(OUTPUT, `${viewport.width}x${viewport.height}-login.png`) });
  await page.getByRole("button", { name: "查看详情", exact: true }).click();
  await page.getByRole("dialog", { name: "检测详情", exact: true }).waitFor();
  if (await page.locator("#startupChecks .check-item").count() !== 12) throw new Error("Startup detail count is incorrect");
  await page.waitForTimeout(240);
  if (viewport.width >= 1024) await page.screenshot({ path: path.join(OUTPUT, `${viewport.width}x${viewport.height}-details.png`) });
  await page.getByRole("dialog", { name: "检测详情", exact: true }).getByRole("button", { name: "关闭", exact: true }).last().click();
  await page.locator("#loginUsername").fill("admin");
  await page.locator("#loginPassword").fill("test-password");
  await page.locator("#loginBtn").click();
  await page.waitForFunction(() => window.__startupOpenCount === 1, null, { timeout: 10000 });
  if (!(await page.locator("#status").textContent()).includes("正在进入工作台")) throw new Error("Login success status was not shown");
  await page.screenshot({ path: path.join(OUTPUT, `${viewport.width}x${viewport.height}-ready.png`) });
  await page.close();
  return layout;
}

async function main() {
  fs.mkdirSync(OUTPUT, { recursive: true });
  const browser = await chromium.launch({ headless: true });
  const results = {};
  try {
    for (const viewport of [{ width: 1024, height: 680 }, { width: 1280, height: 720 }, { width: 390, height: 844 }]) {
      results[`${viewport.width}x${viewport.height}`] = await audit(browser, viewport);
    }
  } finally {
    await browser.close();
  }
  console.log(JSON.stringify({ ok: true, results }, null, 2));
}

main().catch((error) => { console.error(error); process.exit(1); });
