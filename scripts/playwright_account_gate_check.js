const fs = require("fs");
const path = require("path");
const { spawn } = require("child_process");
const { chromium } = require("playwright");

const ROOT = path.resolve(__dirname, "..");
const PYTHON = process.env.YUNYU_PYTHON || "python";
const BASE = "http://127.0.0.1:8899";
const TMP = path.join(ROOT, "tmp", "playwright-account-gate");
const OUTPUT = path.join(ROOT, "output", "playwright", "v143-account-gate");
const PACKAGE_VERSION = JSON.parse(fs.readFileSync(path.join(ROOT, "package.json"), "utf8")).version;
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function waitForServer(proc) {
  const deadline = Date.now() + 60000;
  while (Date.now() < deadline) {
    if (proc.exitCode !== null) throw new Error(`server exited with ${proc.exitCode}`);
    try {
      if ((await fetch(`${BASE}/api/auth/status`)).ok) return;
    } catch {}
    await sleep(300);
  }
  throw new Error("account gate server did not become ready");
}

async function audit(browser, viewport) {
  const page = await browser.newPage({ viewport });
  await page.addInitScript((version) => window.localStorage.setItem(`yunyu-announcement-${version}`, "seen"), PACKAGE_VERSION);
  await page.goto(BASE, { waitUntil: "domcontentloaded" });
  await page.locator(".app-shell").waitFor();
  const mobile = viewport.width <= 960;
  for (const index of [1, 3, 4]) {
    if (mobile) await page.locator(".mobile-menu").click();
    await page.locator(".app-sidebar nav button").nth(index).click();
    await page.locator(".account-gate").waitFor();
    if (await page.locator(".production-page-v130, .publishing-page, .data-page-v130").count()) {
      throw new Error(`account gate did not replace protected page at nav index ${index}`);
    }
    const layout = await page.evaluate(() => ({
      widthFits: document.documentElement.scrollWidth <= innerWidth + 1,
      gateFits: (() => { const rect = document.querySelector(".account-gate")?.getBoundingClientRect(); return Boolean(rect && rect.left >= 0 && rect.right <= innerWidth + 1); })(),
    }));
    if (!layout.widthFits || !layout.gateFits) throw new Error(`${viewport.width}x${viewport.height} gate layout failed: ${JSON.stringify(layout)}`);
    await sleep(260);
    if (index === 1) await page.screenshot({ path: path.join(OUTPUT, `${viewport.width}x${viewport.height}-production-gate.png`) });
  }
  await page.locator(".account-gate .button").click();
  await page.locator(".topbar h1").filter({ hasText: "智能创作" }).waitFor();
  await page.close();
}

async function main() {
  fs.rmSync(TMP, { recursive: true, force: true });
  fs.mkdirSync(TMP, { recursive: true });
  fs.mkdirSync(OUTPUT, { recursive: true });
  const server = spawn(PYTHON, ["-m", "uvicorn", "yunyu_shortvideo_factory.app:app", "--host", "127.0.0.1", "--port", "8899"], {
    cwd: ROOT,
    env: {
      ...process.env,
      PYTHONPATH: path.join(ROOT, "src"),
      YUNYU_PUBLIC_MODE: "0",
      YUNYU_AGENT_DB_PATH: path.join(TMP, "agent.db"),
      YUNYU_PROJECTS_PATH: path.join(TMP, "projects.json"),
      YUNYU_LIBRARY_ROOT: path.join(TMP, "library"),
    },
    stdio: "ignore",
  });
  const browser = await chromium.launch({ headless: true });
  try {
    await waitForServer(server);
    await audit(browser, { width: 1280, height: 720 });
    await audit(browser, { width: 390, height: 844 });
    console.log(JSON.stringify({ ok: true, viewports: ["1280x720", "390x844"] }));
  } finally {
    await browser.close();
    server.kill();
    await sleep(400);
    fs.rmSync(TMP, { recursive: true, force: true });
  }
}

main().catch((error) => { console.error(error); process.exit(1); });
