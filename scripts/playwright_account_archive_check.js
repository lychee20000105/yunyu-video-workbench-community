const fs = require("fs");
const path = require("path");
const { spawn } = require("child_process");
const { chromium } = require("playwright");

const ROOT = path.resolve(__dirname, "..");
const PYTHON = process.env.YUNYU_PYTHON || "python";
const BASE = "http://127.0.0.1:8897";
const TMP = path.join(ROOT, "tmp", "playwright-account-archive");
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
  throw new Error("account archive server did not become ready");
}

async function main() {
  fs.rmSync(TMP, { recursive: true, force: true });
  fs.mkdirSync(TMP, { recursive: true });
  const serverLog = fs.createWriteStream(path.join(TMP, "server.log"));
  const server = spawn(PYTHON, ["-m", "uvicorn", "yunyu_shortvideo_factory.app:app", "--host", "127.0.0.1", "--port", "8897"], {
    cwd: ROOT,
    env: {
      ...process.env,
      PYTHONPATH: path.join(ROOT, "src"),
      YUNYU_PUBLIC_MODE: "0",
      YUNYU_SESSION_SECRET: "verify-account-archive-session-secret-32-chars",
      YUNYU_ADMIN_USERNAME: "admin",
      YUNYU_ADMIN_PASSWORD: "verify-account-archive-password",
      YUNYU_SESSION_COOKIE_SECURE: "0",
      YUNYU_USERS_PATH: path.join(TMP, "users.json"),
      YUNYU_CREDITS_PATH: path.join(TMP, "credits.json"),
      YUNYU_REVOKED_SESSIONS_PATH: path.join(TMP, "revoked_sessions.json"),
      YUNYU_PROJECTS_PATH: path.join(TMP, "projects.json"),
      YUNYU_PUBLISHING_PATH: path.join(TMP, "publishing.json"),
      YUNYU_AGENT_DB_PATH: path.join(TMP, "agent.db"),
      YUNYU_LIBRARY_ROOT: path.join(TMP, "library"),
    },
    stdio: ["ignore", "pipe", "pipe"],
  });
  server.stdout.pipe(serverLog);
  server.stderr.pipe(serverLog);
  const browser = await chromium.launch({ headless: true });
  const page = await browser.newPage({ viewport: { width: 1280, height: 720 } });
  const consoleErrors = [];
  const httpErrors = [];
  page.on("console", (message) => { if (message.type() === "error") consoleErrors.push(message.text()); });
  page.on("response", async (response) => {
    if (response.status() >= 400) httpErrors.push({ status: response.status(), url: response.url(), body: (await response.text().catch(() => "")).slice(0, 500) });
  });
  try {
    await waitForServer(server);
    await page.goto(BASE, { waitUntil: "domcontentloaded" });
    await page.locator(".app-shell").waitFor();
    const announcement = page.getByRole("button", { name: "知道了" });
    await announcement.waitFor({ state: "visible", timeout: 5000 });
    await announcement.click();
    await page.getByRole("button", { name: "新建运营账号" }).click();
    await page.getByLabel("账号名称").fill("归档回归账号");
    const createButton = page.getByRole("button", { name: "创建运营账号", exact: true });
    await page.waitForFunction(() => Array.from(document.querySelectorAll("button")).some((button) => button.textContent?.includes("创建运营账号") && !button.disabled), null, { timeout: 10000 });
    await createButton.click();
    await page.locator(".account-switcher-status").waitFor();
    await page.getByRole("dialog", { name: "新建运营账号" }).waitFor({ state: "hidden", timeout: 5000 });
    const delayedAnnouncement = page.getByRole("button", { name: "知道了" });
    if (await delayedAnnouncement.isVisible().catch(() => false)) await delayedAnnouncement.click();
    const accountId = await page.locator("select[aria-label='切换运营账号']").inputValue();
    if (!accountId) throw new Error("created account was not selected");

    await page.getByRole("button", { name: "归档当前账号" }).click();
    await page.getByRole("button", { name: /已归档账号 1 个/ }).waitFor();
    const afterArchive = await page.evaluate(async () => (await fetch("/api/accounts?include_archived=true")).json());
    const archived = afterArchive.items.find((item) => item.id === accountId);
    if (!archived || archived.status !== "archived") throw new Error(`archive was not persisted: ${JSON.stringify(afterArchive)}`);

    await page.getByRole("button", { name: /已归档账号 1 个/ }).click();
    await page.locator("button[title='恢复账号']").click();
    await page.waitForFunction((id) => {
      const select = document.querySelector("select[aria-label='切换运营账号']");
      return Boolean(select && Array.from(select.options).some((option) => option.value === id));
    }, accountId);
    await page.locator("select[aria-label='切换运营账号']").waitFor({ state: "visible" });
    const afterRestore = await page.evaluate(async () => (await fetch("/api/accounts?include_archived=true")).json());
    const restored = afterRestore.items.find((item) => item.id === accountId);
    if (!restored || restored.status === "archived") throw new Error(`restore was not persisted: ${JSON.stringify(afterRestore)}`);
    if (await page.locator("html").evaluate((node) => node.scrollWidth > window.innerWidth + 1)) throw new Error("account archive flow overflowed horizontally");
    if (consoleErrors.length || httpErrors.length) throw new Error(`browser errors: ${JSON.stringify({ consoleErrors, httpErrors })}`);
    console.log(JSON.stringify({ ok: true, account_id: accountId, final_status: restored.status }));
  } finally {
    await browser.close();
    server.kill();
    await sleep(500);
    serverLog.close();
    fs.rmSync(TMP, { recursive: true, force: true });
  }
}

main().catch((error) => { console.error(error); process.exit(1); });
