const fs = require("fs");
const path = require("path");
const { spawn, spawnSync } = require("child_process");
const { chromium } = require("playwright");
const ROOT = process.cwd();
const port = 8883;
const base = `http://127.0.0.1:${port}`;
const temp = path.join(ROOT, "tmp", "verify-first-password-browser");
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
(async () => {
  fs.rmSync(temp, { recursive: true, force: true });
  fs.mkdirSync(temp, { recursive: true });
  const env = {
    ...process.env,
    PYTHONPATH: path.join(ROOT, "src"),
    PYTHONUTF8: "1",
    YUNYU_PUBLIC_MODE: "1",
    YUNYU_SESSION_SECRET: "browser-first-password-session-secret-32",
    YUNYU_ADMIN_USERNAME: "admin",
    YUNYU_ADMIN_PASSWORD: "QuartzRiver7!Lantern",
    YUNYU_SESSION_COOKIE_SECURE: "0",
    YUNYU_TRUSTED_HOSTS: "127.0.0.1,localhost",
    YUNYU_ALLOWED_ORIGINS: base,
    YUNYU_DATA_ROOT: temp,
    YUNYU_LIBRARY_ROOT: path.join(temp, "library"),
    YUNYU_AGENT_DB_PATH: path.join(temp, "agent.db"),
    YUNYU_PROJECTS_PATH: path.join(temp, "projects.json"),
    YUNYU_USERS_PATH: path.join(temp, "users.json"),
    YUNYU_CREDITS_PATH: path.join(temp, "credits.json"),
    YUNYU_PUBLISHING_PATH: path.join(temp, "publishing.json"),
  };
  const server = spawn("python", ["-m", "uvicorn", "yunyu_shortvideo_factory.app:app", "--host", "127.0.0.1", "--port", String(port)], { cwd: ROOT, env, stdio: ["ignore", "pipe", "pipe"] });
  let log = "";
  server.stdout.on("data", (chunk) => { log += chunk.toString(); });
  server.stderr.on("data", (chunk) => { log += chunk.toString(); });
  const deadline = Date.now() + 60000;
  while (Date.now() < deadline) {
    try { if ((await fetch(`${base}/api/ping`)).ok) break; } catch {}
    if (server.exitCode !== null) throw new Error(`server exited: ${log.slice(-2000)}`);
    await sleep(250);
  }
  const browser = await chromium.launch({ headless: true });
  try {
    const adminPage = await browser.newPage({ viewport: { width: 1280, height: 800 } });
    await adminPage.goto(`${base}/login`, { waitUntil: "networkidle" });
    await adminPage.locator('input[name="username"]').fill("admin");
    await adminPage.locator('input[name="password"]').fill("QuartzRiver7!Lantern");
    await Promise.all([adminPage.waitForURL((url) => !url.pathname.includes("/login")), adminPage.locator('button[type="submit"]').click()]);
    const adminStatus = await (await adminPage.request.get(`${base}/api/auth/status`)).json();
    const created = await adminPage.request.post(`${base}/api/users`, { data: { username: "browser_employee", phone: "13800000099", display_name: "浏览器员工" }, headers: { Origin: base, "X-Yunyu-CSRF": adminStatus.csrf_token } });
    if (!created.ok()) throw new Error(`create user failed: ${created.status()} ${await created.text()}`);
    const temporary = (await created.json()).temporary_password;
    if (!temporary) throw new Error("temporary password missing");
    const userPage = await browser.newPage({ viewport: { width: 390, height: 844 } });
    const errors = [];
    userPage.on("pageerror", (error) => errors.push(error.message));
    await userPage.goto(`${base}/login`, { waitUntil: "networkidle" });
    await userPage.locator('input[name="username"]').fill("browser_employee");
    await userPage.locator('input[name="password"]').fill(temporary);
    await Promise.all([userPage.waitForURL((url) => !url.pathname.includes("/login")), userPage.locator('button[type="submit"]').click()]);
    await userPage.getByRole("dialog", { name: "先更新临时密码" }).waitFor({ timeout: 15000 });
    const bodyText = await userPage.locator("body").innerText();
    if (bodyText.includes("本机管理员")) throw new Error("wrong fallback identity rendered");
    if (errors.length) throw new Error(`browser errors: ${errors.join("; ")}`);
    const layout = await userPage.evaluate(() => ({ widthFits: document.documentElement.scrollWidth <= innerWidth + 1, dialogVisible: Boolean(document.querySelector('[role="dialog"]')?.getBoundingClientRect().height) }));
    if (!layout.widthFits || !layout.dialogVisible) throw new Error(`mobile password dialog layout failed: ${JSON.stringify(layout)}`);
    console.log(JSON.stringify({ ok: true, firstLoginPasswordDialog: true, mobileWidthFits: layout.widthFits }));
  } finally {
    await browser.close();
    server.kill();
    await sleep(300);
    fs.rmSync(temp, { recursive: true, force: true });
  }
})().catch((error) => { console.error(error); process.exit(1); });
