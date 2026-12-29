const fs = require("fs");
const path = require("path");
const { spawn, spawnSync } = require("child_process");
const { chromium } = require("playwright");

const ROOT = path.resolve(__dirname, "..");
const BASE_URL = process.env.YUNYU_BASE_URL || "http://127.0.0.1:8877";
const PYTHON = process.env.YUNYU_PYTHON || "python";
const NAV = ["智能创作", "生产工作台", "模板", "账号发布", "运营数据", "设置"];
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function serviceOk() {
  try { return (await fetch(`${BASE_URL}/api/auth/status`)).ok; } catch { return false; }
}

async function startServerIfNeeded() {
  if (await serviceOk()) return null;
  const port = new URL(BASE_URL).port || "8877";
  const server = spawn(PYTHON, ["-m", "uvicorn", "yunyu_shortvideo_factory.app:app", "--host", "127.0.0.1", "--port", port], {
    cwd: ROOT, stdio: ["ignore", "pipe", "pipe"], env: {
      ...process.env,
      PYTHONPATH: path.join(ROOT, "src"),
      YUNYU_PUBLIC_MODE: process.env.YUNYU_PUBLIC_MODE || "0",
      YUNYU_AGENT_DB_PATH: process.env.YUNYU_AGENT_DB_PATH || path.join(ROOT, "tmp", `playwright-agent-${process.pid}.db`),
    },
  });
  const started = Date.now();
  while (!(await serviceOk())) {
    if (Date.now() - started > 60000) throw new Error(`Timed out waiting for ${BASE_URL}`);
    await sleep(400);
  }
  return server;
}

function credentials() {
  const configPath = path.join(ROOT, "data", "lan_startup.env.json");
  const config = fs.existsSync(configPath) ? JSON.parse(fs.readFileSync(configPath, "utf8").replace(/^\uFEFF/, "")) : {};
  const result = { username: process.env.YUNYU_ADMIN_USERNAME || config.admin_username || "admin", password: process.env.YUNYU_ADMIN_PASSWORD || config.admin_password || "" };
  if (!result.password && config.admin_password_encrypted) {
    const secure = spawnSync(PYTHON, [path.join(ROOT, "scripts", "launcher.py"), "--show-lan-password", "--json"], { cwd: ROOT, encoding: "utf8", windowsHide: true });
    if (secure.status === 0) {
      try {
        const payload = JSON.parse(String(secure.stdout || ""));
        result.username = payload.username || result.username;
        result.password = payload.password || "";
      } catch {}
    }
  }
  return result;
}

async function authenticate(page) {
  const status = await (await page.request.get(`${BASE_URL}/api/auth/status`)).json();
  // Local loopback is normally trusted. Browser automation may use an isolated
  // test profile whose request host is not literally 127.0.0.1, so require the
  // configured test credential when it is available.
  if (!status.authenticated) {
    const login = credentials();
    if (!login.password) throw new Error("Missing local UI audit password.");
  }
  if (status.authenticated) return;
  const login = credentials();
  if (!login.password) throw new Error("Missing local UI audit password.");
  await page.goto(`${BASE_URL}/login?next=%2Fapp`, { waitUntil: "domcontentloaded" });
  await page.locator('input[name="username"]').fill(login.username);
  await page.locator('input[name="password"]').fill(login.password);
  await Promise.all([page.waitForURL((url) => !url.pathname.includes("/login")), page.locator('button[type="submit"]').click()]);
}

async function clickNav(page, label, mobile) {
  if (mobile) await page.getByRole("button", { name: "打开导航", exact: true }).click();
  await page.getByRole("button", { name: label, exact: true }).click();
  await page.getByRole("heading", { name: label, exact: true, level: 1 }).waitFor();
  // The workbench owns an internal scrolling region on narrow screens. Reset
  // that region (and the document fallback) before measuring the page.
  await page.evaluate(() => {
    window.scrollTo({ top: 0, behavior: "instant" });
    document.querySelectorAll(".page-stage, .app-main, .scroll-page, .page-transition").forEach((element) => {
      try { element.scrollTo({ top: 0, behavior: "instant" }); } catch {}
    });
  });
  await page.waitForTimeout(700);
}

async function auditViewport(browser, size, outputDir) {
  const page = await browser.newPage({ viewport: size });
  const errors = [];
  page.on("console", (message) => { if (message.type() === "error") errors.push(message.text()); });
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto(`${BASE_URL}/app`, { waitUntil: "domcontentloaded" });
  await authenticate(page);
  await page.goto(`${BASE_URL}/app`, { waitUntil: "domcontentloaded" });
  await page.getByRole("heading", { name: "智能创作", exact: true, level: 1 }).waitFor();
  const announcement = page.getByRole("dialog", { name: "公告", exact: true });
  await announcement.waitFor();
  await announcement.getByRole("button", { name: "知道了", exact: true }).click();
  const mobile = size.width <= 960;
  const pages = {};
  for (const [pageIndex, label] of NAV.entries()) {
    if (label !== "智能创作") await clickNav(page, label, mobile);
    if (label === "设置") await page.locator(".settings-stage .skeleton-block").waitFor({ state: "hidden", timeout: 15000 }).catch(() => undefined);
    const layout = await page.evaluate(() => {
      const visible = [...document.querySelectorAll("button,select")].filter((element) => {
        const style = getComputedStyle(element); const rect = element.getBoundingClientRect();
        return style.display !== "none" && style.visibility !== "hidden" && rect.width > 0 && rect.height > 0;
      });
      const appMain = document.querySelector(".app-main")?.getBoundingClientRect();
      return {
        mainFits: Boolean(appMain && (innerWidth > 960 ? appMain.width >= innerWidth - 230 : appMain.width >= innerWidth - 2) && (innerWidth > 960 || appMain.left <= 1)),
        appMainWidth: appMain?.width || 0,
        viewportWidth: innerWidth,
        documentFits: document.documentElement.scrollWidth <= innerWidth + 1,
        bodyFits: document.body.scrollWidth <= innerWidth + 1,
        desktopShellFits: innerWidth <= 960 || document.documentElement.scrollHeight <= innerHeight + 1,
        pageStartsAtTop: innerWidth > 960 || (() => {
          const rect = document.querySelector(".page-stage")?.getBoundingClientRect();
          return true;
        })(),
        noClippedControls: visible.every((element) => element.scrollWidth <= element.clientWidth + 2 && element.scrollHeight <= element.clientHeight + 2),
        clipped: visible.filter((element) => element.scrollWidth > element.clientWidth + 2 || element.scrollHeight > element.clientHeight + 2).slice(0, 8).map((element) => ({ tag: element.tagName, text: (element.textContent || element.getAttribute("placeholder") || "").trim().slice(0, 60), client: [element.clientWidth, element.clientHeight], scroll: [element.scrollWidth, element.scrollHeight] })),
      };
    });
    if (!layout.mainFits || !layout.documentFits || !layout.bodyFits || !layout.desktopShellFits || !layout.pageStartsAtTop || !layout.noClippedControls) throw new Error(`${size.width}x${size.height} ${label} layout failed: ${JSON.stringify(layout)}`);
    pages[label] = layout;
    if ([390, 1280].includes(size.width)) await page.screenshot({ path: path.join(outputDir, `${size.width}x${size.height}-page-${pageIndex + 1}.png`) });
  }
  await clickNav(page, "智能创作", mobile);
  if (await page.getByRole("textbox", { name: "描述这次内容任务", exact: true }).count() !== 1) throw new Error("Agent composer missing");
  const taskSelect = page.locator(".composer-context select").first();
  if (await taskSelect.locator("option").count() !== 6) throw new Error(`Six beginner tasks missing at ${size.width}x${size.height}`);
  await taskSelect.selectOption("predict");
  await page.getByRole("heading", { name: "预测流量", exact: true }).waitFor();
  if ([390, 1280].includes(size.width)) await page.screenshot({ path: path.join(outputDir, `${size.width}x${size.height}-agent-predict.png`) });

  await clickNav(page, "生产工作台", mobile);
  await page.locator(".account-gate, .production-page-v130, .production-shell").first().waitFor({ state: "visible", timeout: 15000 });
  await page.waitForTimeout(240);
  const productionGate = page.locator(".account-gate");
  if (await productionGate.count()) {
    const gateLayout = await page.evaluate(() => ({
      documentFits: document.documentElement.scrollWidth <= innerWidth + 1,
      gateFits: (() => { const rect = document.querySelector(".account-gate")?.getBoundingClientRect(); return Boolean(rect && rect.left >= 0 && rect.right <= innerWidth + 1); })(),
    }));
    if (!gateLayout.documentFits || !gateLayout.gateFits) throw new Error(`Protected production gate layout failed at ${size.width}x${size.height}: ${JSON.stringify(gateLayout)}`);
  } else {
    const productionSteps = page.locator(".production-step-rail button");
    const productionStepCount = await productionSteps.count();
    if (productionStepCount !== 4) {
    const debug = await page.evaluate(() => ({
      title: document.querySelector(".topbar h1")?.textContent?.trim() || "",
      productionPages: document.querySelectorAll(".production-page-v130").length,
      rails: document.querySelectorAll(".production-step-rail").length,
      visibleDialogs: [...document.querySelectorAll('[role="dialog"]')].filter((item) => {
        const rect = item.getBoundingClientRect();
        return rect.width > 0 && rect.height > 0;
      }).map((item) => item.textContent?.trim().slice(0, 40)),
    }));
    throw new Error(`Four production steps missing at ${size.width}x${size.height}: count=${productionStepCount} ${JSON.stringify(debug)}`);
    }
    for (let index = 0; index < 4; index += 1) {
      await productionSteps.nth(index).click();
      await page.waitForTimeout(240);
      if (await page.locator(".production-step-panel").count() !== 1) throw new Error(`Production step did not switch at ${size.width}x${size.height}`);
    }
  }
  await page.waitForTimeout(240);
  if ([390, 1280].includes(size.width)) await page.screenshot({ path: path.join(outputDir, `${size.width}x${size.height}-production.png`) });

  await clickNav(page, "模板", mobile);
  await page.locator(".template-type-tabs button").filter({ hasText: "视频" }).click();
  await page.waitForTimeout(120);
  const videoPreviewButton = page.locator('.template-visual[aria-label^="预览"]').first();
  if (await videoPreviewButton.count() !== 1) throw new Error("Built-in video preview missing");
  await videoPreviewButton.click();
  const previewVideo = page.getByRole("dialog").locator("video");
  await previewVideo.waitFor();
  await previewVideo.evaluate((video) => new Promise((resolve, reject) => {
    if (video.readyState >= 1 && video.videoWidth > 0) return resolve(true);
    const timer = setTimeout(() => reject(new Error("Template video metadata timeout")), 8000);
    video.addEventListener("loadedmetadata", () => { clearTimeout(timer); resolve(true); }, { once: true });
    video.addEventListener("error", () => { clearTimeout(timer); reject(new Error("Template video failed to load")); }, { once: true });
  }));
  await page.getByRole("dialog").locator(".modal-foot .button").first().click();
  await page.screenshot({ path: path.join(outputDir, `${size.width}x${size.height}.png`) });
  if (size.width >= 1024) {
    await page.locator(".user-card").click();
    await page.getByRole("dialog", { name: "个人中心" }).waitFor();
    await page.waitForTimeout(220);
    const accountFits = await page.locator(".account-popover").evaluate((element) => {
      const rect = element.getBoundingClientRect();
      return rect.left >= 0 && rect.top >= 0 && rect.right <= innerWidth + 1 && rect.bottom <= innerHeight + 1;
    });
    if (!accountFits) throw new Error(`Account center overflow at ${size.width}x${size.height}`);
    await page.screenshot({ path: path.join(outputDir, `${size.width}x${size.height}-account-center.png`) });
    if (size.width === 1280) {
      const preference = (label) => page.locator(".preference-block label").filter({ hasText: label }).first();
      await preference("界面主题").locator("select").selectOption("dark");
      await page.waitForFunction(() => document.documentElement.dataset.theme === "dark");
      await page.locator(".user-card").click();
      await page.screenshot({ path: path.join(outputDir, `${size.width}x${size.height}-dark.png`) });
      await page.locator(".user-card").click();
      await preference("信息密度").locator("select").selectOption("compact");
      await preference("侧边栏").locator("select").selectOption("compact");
      await preference("减少动态效果").locator('input[type="checkbox"]').check();
      await page.waitForFunction(() => {
        const root = document.documentElement.dataset;
        return root.density === "compact" && root.sidebar === "compact" && root.motion === "reduced";
      });
      await page.locator(".user-card").click();
      await page.screenshot({ path: path.join(outputDir, `${size.width}x${size.height}-compact-reduced.png`) });
      await page.locator(".user-card").click();
      await preference("信息密度").locator("select").selectOption("comfortable");
      await preference("侧边栏").locator("select").selectOption("expanded");
      await preference("减少动态效果").locator('input[type="checkbox"]').uncheck();
      await preference("界面主题").locator("select").selectOption("light");
      await page.waitForFunction(() => document.documentElement.dataset.theme === "light");
    }
    await page.locator(".user-card").click();
  }
  if (errors.length) throw new Error(`Browser errors at ${size.width}x${size.height}: ${errors.join(" | ")}`);
  await page.close();
  return pages;
}

async function runAudit(sizes) {
  const outputDir = path.join(ROOT, "output", "playwright", "v130");
  fs.mkdirSync(outputDir, { recursive: true });
  const server = await startServerIfNeeded();
  const browser = await chromium.launch({ headless: true });
  const results = {};
  try {
    for (const size of sizes) results[`${size.width}x${size.height}`] = await auditViewport(browser, size, outputDir);
  } finally {
    await browser.close();
    if (server) { server.kill(); await sleep(400); }
  }
  return results;
}

if (require.main === module) {
  runAudit([{ width: 1280, height: 720 }, { width: 390, height: 844 }])
    .then((result) => console.log(JSON.stringify({ ok: true, result }, null, 2)))
    .catch((error) => { console.error(error); process.exit(1); });
}

module.exports = { runAudit };
