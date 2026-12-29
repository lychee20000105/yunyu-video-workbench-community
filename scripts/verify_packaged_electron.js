const fs = require("fs");
const path = require("path");
const { spawn, spawnSync } = require("child_process");

const ROOT = path.resolve(__dirname, "..");
const SCALE = String(process.env.YUNYU_ELECTRON_SCALE || "").trim();
const SCALE_SUFFIX = SCALE ? `-${SCALE.replace(/[^0-9.]/g, "")}` : "";
const TEST_ROOT = path.join(ROOT, "tmp", `verify_packaged_electron${SCALE_SUFFIX}`);
const PACKAGE_VERSION = JSON.parse(fs.readFileSync(path.join(ROOT, "package.json"), "utf8")).version;
const ANNOUNCEMENT_KEY = `yunyu-announcement-${PACKAGE_VERSION}`;
const OUTPUT_DIR = path.join(ROOT, "output", "playwright", `electron-v${PACKAGE_VERSION}`);
const RESULT_FILE = path.join(TEST_ROOT, "result.json");
const LAUNCH_FILE = path.join(TEST_ROOT, "launch.json");
const CDP_CONNECT_TIMEOUT_MS = 15_000;
const CDP_COMMAND_TIMEOUT_MS = 20_000;

function writeResult(value) {
  fs.mkdirSync(TEST_ROOT, { recursive: true });
  fs.writeFileSync(RESULT_FILE, JSON.stringify(value, null, 2), "utf8");
}

function captureNativeWindow(processId, screenshotPath) {
  const script = [
    "Add-Type -AssemblyName System.Windows.Forms",
    "Add-Type -AssemblyName System.Drawing",
    "$signature = 'using System; using System.Runtime.InteropServices; public static class YunyuNativeWindow { [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left; public int Top; public int Right; public int Bottom; } [DllImport(\"user32.dll\")] public static extern bool GetWindowRect(IntPtr handle, out RECT rect); [DllImport(\"user32.dll\")] public static extern bool SetForegroundWindow(IntPtr handle); [DllImport(\"user32.dll\")] public static extern bool ShowWindow(IntPtr handle, int command); }'",
    "Add-Type -TypeDefinition $signature",
    "$process = Get-Process -Id ([int]$env:YUNYU_CAPTURE_PID)",
    "$handle = $process.MainWindowHandle",
    "if ($handle -eq [IntPtr]::Zero) { throw 'Electron main window handle is unavailable' }",
    "[YunyuNativeWindow]::ShowWindow($handle, 9) | Out-Null",
    "[YunyuNativeWindow]::SetForegroundWindow($handle) | Out-Null",
    "Start-Sleep -Milliseconds 300",
    "$rect = New-Object YunyuNativeWindow+RECT",
    "if (-not [YunyuNativeWindow]::GetWindowRect($handle, [ref]$rect)) { throw 'Unable to read Electron window bounds' }",
    "$width = $rect.Right - $rect.Left; $height = $rect.Bottom - $rect.Top",
    "if ($width -lt 100 -or $height -lt 100) { throw 'Electron window bounds are invalid' }",
    "$bitmap = New-Object System.Drawing.Bitmap($width, $height)",
    "$graphics = [System.Drawing.Graphics]::FromImage($bitmap)",
    "$graphics.CopyFromScreen($rect.Left, $rect.Top, 0, 0, $bitmap.Size)",
    "$bitmap.Save($env:YUNYU_CAPTURE_PATH, [System.Drawing.Imaging.ImageFormat]::Png)",
    "$graphics.Dispose()",
    "$bitmap.Dispose()",
  ].join("; ");
  const result = spawnSync("powershell.exe", ["-NoProfile", "-NonInteractive", "-Command", script], {
    cwd: ROOT,
    encoding: "utf8",
    windowsHide: true,
    env: {
      ...process.env,
      YUNYU_CAPTURE_PID: String(processId),
      YUNYU_CAPTURE_PATH: screenshotPath,
    },
  });
  if (result.status !== 0 || !fs.existsSync(screenshotPath)) {
    throw new Error(`Native Electron window capture failed: ${String(result.stderr || result.stdout || "unknown error").trim()}`);
  }
}

async function verifySingleInstance(launch) {
  const second = spawn(launch.executable, [], {
    cwd: path.dirname(launch.executable),
    env: {
      ...process.env,
      YUNYU_ELECTRON_TEST: "1",
      YUNYU_ELECTRON_TEST_USER_DATA: path.join(TEST_ROOT, "profile"),
    },
    stdio: "ignore",
    windowsHide: true,
  });
  const result = await Promise.race([
    new Promise((resolve) => second.once("exit", (code, signal) => resolve({ exited: true, code, signal }))),
    new Promise((resolve) => setTimeout(() => resolve({ exited: false }), 6000)),
  ]);
  if (!result.exited) {
    second.kill();
    throw new Error("A second packaged Electron instance stayed open");
  }
  return result;
}

function credentials() {
  const configPath = path.join(ROOT, "data", "lan_startup.env.json");
  const config = fs.existsSync(configPath)
    ? JSON.parse(fs.readFileSync(configPath, "utf8").replace(/^\uFEFF/, ""))
    : {};
  const result = {
    username: process.env.YUNYU_ADMIN_USERNAME || config.admin_username || "admin",
    password: process.env.YUNYU_ADMIN_PASSWORD || config.admin_password || "",
  };
  if (!result.password && config.admin_password_encrypted) {
    const python = process.env.YUNYU_PYTHON || path.join(ROOT, ".venv", "Scripts", "python.exe");
    const secure = spawnSync(
      python,
      [path.join(ROOT, "scripts", "launcher.py"), "--show-lan-password", "--json"],
      { cwd: ROOT, encoding: "utf8", windowsHide: true },
    );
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

async function waitForTarget(port) {
  const started = Date.now();
  while (Date.now() - started < 60000) {
    try {
      const response = await fetch(`http://127.0.0.1:${port}/json/list`);
      if (response.ok) {
        const targets = await response.json();
        const target = targets.find((item) => item.type === "page" && item.webSocketDebuggerUrl);
        if (target) return { target, targets };
      }
    } catch {}
    await new Promise((resolve) => setTimeout(resolve, 250));
  }
  throw new Error("Timed out waiting for packaged Electron CDP");
}

class CdpClient {
  constructor(url) {
    this.url = url;
    this.nextId = 1;
    this.pending = new Map();
  }

  async connect() {
    this.keepAlive = setInterval(() => {}, 1000);
    this.socket = new WebSocket(this.url);
    await new Promise((resolve, reject) => {
      const timeout = setTimeout(() => reject(new Error("Timed out opening the Electron CDP socket")), CDP_CONNECT_TIMEOUT_MS);
      const finish = (callback, value) => {
        clearTimeout(timeout);
        callback(value);
      };
      this.socket.addEventListener("open", () => finish(resolve), { once: true });
      this.socket.addEventListener("error", (error) => finish(reject, error), { once: true });
    });
    this.socket.addEventListener("message", (event) => {
      const message = JSON.parse(String(event.data));
      if (!message.id || !this.pending.has(message.id)) return;
      const { resolve, reject, timeout } = this.pending.get(message.id);
      this.pending.delete(message.id);
      clearTimeout(timeout);
      if (message.error) reject(new Error(message.error.message || JSON.stringify(message.error)));
      else resolve(message.result || {});
    });
    const rejectPending = (reason) => {
      for (const { reject, timeout } of this.pending.values()) {
        clearTimeout(timeout);
        reject(new Error(reason));
      }
      this.pending.clear();
    };
    this.socket.addEventListener("close", () => rejectPending("CDP target closed"));
    this.socket.addEventListener("error", (error) => rejectPending(error.message || "CDP socket failed"));
    await this.send("Runtime.enable");
    await this.send("Page.enable");
  }

  send(method, params = {}, timeoutMs = CDP_COMMAND_TIMEOUT_MS) {
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      const timeout = setTimeout(() => {
        if (!this.pending.has(id)) return;
        this.pending.delete(id);
        reject(new Error(`Timed out waiting for Electron CDP command: ${method}`));
      }, timeoutMs);
      this.pending.set(id, { resolve, reject, timeout });
      this.socket.send(JSON.stringify({ id, method, params }));
    });
  }

  async evaluate(expression) {
    const response = await this.send("Runtime.evaluate", {
      expression,
      awaitPromise: true,
      returnByValue: true,
      userGesture: true,
    });
    if (response.exceptionDetails) {
      throw new Error(response.exceptionDetails.exception?.description || response.exceptionDetails.text || "CDP evaluation failed");
    }
    return response.result?.value;
  }

  close() {
    clearInterval(this.keepAlive);
    if (this.socket?.readyState === WebSocket.OPEN) this.socket.close();
  }

  closeWindow() {
    if (this.socket?.readyState !== WebSocket.OPEN) return;
    this.socket.send(JSON.stringify({
      id: this.nextId++,
      method: "Runtime.evaluate",
      params: { expression: "window.close()", userGesture: true },
    }));
  }
}

async function waitFor(cdp, expression, message, timeout = 60000) {
  const started = Date.now();
  while (Date.now() - started < timeout) {
    try {
      if (await cdp.evaluate(`Boolean(${expression})`)) return;
    } catch {}
    await new Promise((resolve) => setTimeout(resolve, 200));
  }
  throw new Error(message);
}

async function clickByText(cdp, selector, text) {
  const clicked = await cdp.evaluate(`(() => {
    const element = [...document.querySelectorAll(${JSON.stringify(selector)})]
      .find((item) => (item.textContent || "").trim() === ${JSON.stringify(text)});
    if (!element) return false;
    element.click();
    return true;
  })()`);
  if (!clicked) throw new Error(`Control missing: ${text}`);
}

async function fill(cdp, selector, value) {
  const changed = await cdp.evaluate(`(() => {
    const element = document.querySelector(${JSON.stringify(selector)});
    if (!element) return false;
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set;
    setter.call(element, ${JSON.stringify(value)});
    element.dispatchEvent(new Event("input", { bubbles: true }));
    element.dispatchEvent(new Event("change", { bubbles: true }));
    return true;
  })()`);
  if (!changed) throw new Error(`Input missing: ${selector}`);
}

async function selectOption(cdp, selector, value) {
  const changed = await cdp.evaluate(`(() => {
    const element = document.querySelector(${JSON.stringify(selector)});
    if (!element) return false;
    const setter = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set;
    setter.call(element, ${JSON.stringify(value)});
    element.dispatchEvent(new Event("change", { bubbles: true }));
    return element.value === ${JSON.stringify(value)};
  })()`);
  if (!changed) throw new Error(`Select option missing: ${selector}=${value}`);
}

async function pressKey(cdp, key, modifiers = 0) {
  const code = key === "Escape" ? "Escape" : key;
  const virtualKeyCode = key === "Tab" ? 9 : undefined;
  await cdp.send("Page.bringToFront");
  await cdp.send("Input.dispatchKeyEvent", {
    type: key === "Tab" ? "rawKeyDown" : "keyDown",
    key,
    code,
    modifiers,
    windowsVirtualKeyCode: virtualKeyCode,
    nativeVirtualKeyCode: virtualKeyCode,
  });
  await cdp.send("Input.dispatchKeyEvent", {
    type: "keyUp",
    key,
    code,
    modifiers,
    windowsVirtualKeyCode: virtualKeyCode,
    nativeVirtualKeyCode: virtualKeyCode,
  });
}

async function pressKeyUntil(cdp, key, expression, message) {
  for (let attempt = 0; attempt < 3; attempt += 1) {
    await pressKey(cdp, key);
    try {
      await waitFor(cdp, expression, message, 1800);
      return;
    } catch {}
  }
  throw new Error(message);
}

async function run() {
  if (!fs.existsSync(LAUNCH_FILE)) throw new Error(`Packaged Electron launch record missing: ${LAUNCH_FILE}`);
  const launch = JSON.parse(fs.readFileSync(LAUNCH_FILE, "utf8"));
  fs.mkdirSync(OUTPUT_DIR, { recursive: true });
  writeResult({ ok: false, step: "attaching", pid: launch.pid, port: launch.port });

  let cdp;
  try {
    const { target, targets } = await waitForTarget(launch.port);
    writeResult({ ok: false, step: "cdp-ready", targets });
    cdp = new CdpClient(target.webSocketDebuggerUrl);
    await cdp.connect();

    const singleInstance = await verifySingleInstance(launch);

    await waitFor(cdp, `document.querySelector("#loginCard")`, "Desktop startup page did not render");
    await waitFor(cdp, `/已连接/.test(document.querySelector("#serverBadge")?.textContent || "")`, "Desktop client did not connect to the backend");

    const preloadContract = await cdp.evaluate(`(async () => {
      const client = window.YunyuClient;
      const startupKeys = ["getConfig", "probeServer", "loginServer", "openServer", "checkUpdate", "installUpdate", "saveServerUrl", "resetServerUrl", "startBackend"];
      if (!startupKeys.every((key) => typeof client?.[key] === "function")) return { supported: false };
      const config = await client.getConfig();
      return { supported: true, configPath: config.configPath || "" };
    })()`);
    if (!preloadContract.supported) throw new Error("Packaged preload is missing required startup IPC");
    if (!path.resolve(preloadContract.configPath).toLowerCase().startsWith(path.resolve(TEST_ROOT).toLowerCase())) {
      throw new Error(`Electron test escaped isolated profile: ${preloadContract.configPath}`);
    }

    const loginVisible = await cdp.evaluate(`!document.querySelector("#loginForm")?.hidden`);
    if (loginVisible) {
      const login = credentials();
      if (!login.password) throw new Error("Missing local UI audit password");
      await fill(cdp, "#loginUsername", login.username);
      await fill(cdp, "#loginPassword", login.password);
      await cdp.evaluate(`document.querySelector("#loginBtn").click()`);
    }
    await waitFor(cdp, `document.querySelector(".app-sidebar nav")`, "Workbench did not open automatically", 30000);
    const workbenchSession = await cdp.evaluate(`Promise.all([
      fetch("/api/auth/status").then(async (response) => ({ status: response.status, data: await response.json() })),
      fetch("/api/preferences").then(async (response) => ({ status: response.status, data: await response.json() })),
    ]).then(([auth, preferences]) => ({ auth, preferences }))`);
    if (!workbenchSession?.auth?.data?.authenticated || workbenchSession?.preferences?.status !== 200) {
      throw new Error(`Desktop login did not persist into the workbench: ${JSON.stringify(workbenchSession)}`);
    }
    const remoteIpc = await cdp.evaluate(`Object.keys(window.YunyuClient || {}).sort()`);
    const expectedRemoteIpc = ["accountBrowserStatus", "auditAccountEnvironment", "clearAccountBrowserData", "openAccountBrowser", "testAccountBrowserProxy"];
    if (JSON.stringify(remoteIpc) !== JSON.stringify(expectedRemoteIpc)) {
      throw new Error(`Remote workbench received privileged startup IPC: ${JSON.stringify(remoteIpc)}`);
    }
    await cdp.evaluate(`localStorage.removeItem(${JSON.stringify(ANNOUNCEMENT_KEY)}); window.__yunyuBeforeReload = true; location.reload()`);
    await waitFor(cdp, `!window.__yunyuBeforeReload && document.readyState === "complete" && document.querySelector(".app-sidebar nav")`, "Workbench did not reload");
    const announcementExpression = `[...document.querySelectorAll('[role="dialog"]')].some((item) => item.querySelector("h2")?.textContent.trim() === "公告")`;
    try {
      await waitFor(cdp, announcementExpression, "Announcement did not appear after login", 30000);
    } catch {
      const announcementState = await cdp.evaluate(`({
        key: localStorage.getItem(${JSON.stringify(ANNOUNCEMENT_KEY)}),
        readyState: document.readyState,
        dialogs: [...document.querySelectorAll('[role="dialog"]')].map((item) => item.getAttribute("aria-label") || item.textContent.trim().slice(0, 30)),
        title: document.title,
      })`);
      throw new Error(`Announcement did not appear after login: ${JSON.stringify(announcementState)}`);
    }
    await clickByText(cdp, ".modal-foot button", "知道了");
    await waitFor(cdp, `!(${announcementExpression})`, "Announcement did not close");
    await clickByText(cdp, ".app-sidebar nav button", "智能创作");
    await waitFor(cdp, `[...document.querySelectorAll("h1")].some((item) => item.textContent.trim() === "智能创作")`, "Smart creation page did not open");

    let keyboardFocus = { skipped: true, reason: "scaling layout run" };
    if (!SCALE) {
      await cdp.evaluate(`document.querySelector(".app-sidebar nav button")?.focus()`);
      await pressKey(cdp, "Tab");
      keyboardFocus = await cdp.evaluate(`(() => {
        const element = document.activeElement;
        if (!element || element === document.body) return null;
        const rect = element.getBoundingClientRect();
        return { tag: element.tagName, text: (element.textContent || element.getAttribute("aria-label") || "").trim().slice(0, 40), visible: rect.width > 0 && rect.height > 0 };
      })()`);
      if (!keyboardFocus?.visible) {
        const focusState = await cdp.evaluate(`(() => {
          const element = document.activeElement;
          if (!element) return { active: null, readyState: document.readyState };
          const rect = element.getBoundingClientRect();
          return {
            active: element.tagName,
            id: element.id || "",
            className: String(element.className || "").slice(0, 120),
            tabIndex: element.tabIndex,
            width: rect.width,
            height: rect.height,
            readyState: document.readyState,
          };
        })()`);
        throw new Error(`Keyboard focus did not enter the workbench: ${JSON.stringify(focusState)}`);
      }

      await selectOption(cdp, ".composer-context select", "predict");
      await waitFor(cdp, `[...document.querySelectorAll("h2")].some((item) => item.textContent.trim() === "预测流量")`, "Beginner traffic prediction task is missing");
    }

    if (!SCALE) {
      await cdp.evaluate(`document.querySelector(".user-card").focus(); document.querySelector(".user-card").click()`);
      await waitFor(cdp, `document.querySelector('[role="dialog"][aria-label="个人中心"]')`, "Personal center did not open");
      await pressKeyUntil(cdp, "Escape", `!document.querySelector('[role="dialog"][aria-label="个人中心"]')`, "Personal center did not close with Escape");

      await clickByText(cdp, ".app-sidebar nav button", "模板");
      await waitFor(cdp, `[...document.querySelectorAll("h1")].some((item) => item.textContent.trim() === "模板")`, "Template page did not open");
      const previewOpened = await cdp.evaluate(`(() => {
        const videoTab = [...document.querySelectorAll(".template-type-tabs button")].find((item) => item.textContent.includes("视频"));
        videoTab?.click();
        return Boolean(videoTab);
      })()`);
      if (!previewOpened) throw new Error("Video template category is missing");
      await waitFor(cdp, `document.querySelector('.template-visual[aria-label^="预览"]')`, "Template preview trigger is missing");
      await cdp.evaluate(`(() => {
        const trigger = document.querySelector('.template-visual[aria-label^="预览"]');
        trigger.focus();
        trigger.click();
      })()`);
      await waitFor(cdp, `document.querySelector('[role="dialog"][aria-modal="true"]')`, "Template preview modal did not open");
      await waitFor(cdp, `document.querySelector('[role="dialog"][aria-modal="true"]')?.contains(document.activeElement)`, "Modal did not receive focus");
      await pressKeyUntil(cdp, "Escape", `!document.querySelector('[role="dialog"][aria-modal="true"]')`, "Modal did not close with Escape");
      const focusRestored = await cdp.evaluate(`document.activeElement?.matches('.template-visual[aria-label^="预览"]')`);
      if (!focusRestored) throw new Error("Modal did not restore focus to its trigger");
    }

    await clickByText(cdp, ".app-sidebar nav button", "账号发布");
    await waitFor(cdp, `[...document.querySelectorAll("h1")].some((item) => item.textContent.trim() === "账号发布")`, "Publishing page did not open");
    if (await cdp.evaluate(`Boolean(document.querySelector(".browser-notice"))`)) {
      throw new Error("Packaged Electron incorrectly rendered the browser-only notice");
    }

    await clickByText(cdp, ".app-sidebar nav button", "设置");
    await waitFor(cdp, `[...document.querySelectorAll(".settings-tabs button")].some((item) => item.textContent.includes("用户与积分"))`, "Admin user center tab is missing");
    await cdp.evaluate(`[...document.querySelectorAll(".settings-tabs button")].find((item) => item.textContent.includes("用户与积分")).click()`);
    await waitFor(cdp, `[...document.querySelectorAll("h2")].some((item) => item.textContent.trim() === "用户与积分中心")`, "Admin user center is missing");
    const layout = await cdp.evaluate(`(() => {
      const controls = [...document.querySelectorAll("button,input,select,textarea")].filter((element) => {
        const rect = element.getBoundingClientRect();
        const style = getComputedStyle(element);
        return rect.width > 0 && rect.height > 0 && style.visibility !== "hidden" && style.display !== "none";
      });
      return {
        innerWidth,
        innerHeight,
        devicePixelRatio,
        widthFits: document.documentElement.scrollWidth <= innerWidth + 1 && document.body.scrollWidth <= innerWidth + 1,
        shellFits: innerWidth <= 960 || document.documentElement.scrollHeight <= innerHeight + 1,
        employeeTableFits: !document.querySelector(".employee-table") || document.querySelector(".employee-table").scrollWidth <= document.querySelector(".employee-table").clientWidth + 2,
        controlsFit: controls.every((element) => element.scrollWidth <= element.clientWidth + 2 && element.scrollHeight <= element.clientHeight + 2),
      };
    })()`);
    if (!layout.widthFits || !layout.shellFits || !layout.employeeTableFits || !layout.controlsFit) {
      throw new Error(`Packaged Electron layout failed at ${launch.scale || "system"} scale: ${JSON.stringify(layout)}`);
    }
    const screenshotPath = path.join(OUTPUT_DIR, `packaged-settings${SCALE_SUFFIX}.png`);
    if (SCALE) {
      // Chromium's Page.captureScreenshot can hang under forced Windows DPI. Capture the visible native window instead.
      await cdp.send("Page.bringToFront");
      await new Promise((resolve) => setTimeout(resolve, 300));
      captureNativeWindow(launch.pid, screenshotPath);
    } else {
      const screenshot = await cdp.send("Page.captureScreenshot", { format: "png", fromSurface: true }, 60000);
      fs.writeFileSync(screenshotPath, Buffer.from(screenshot.data, "base64"));
    }

    const result = {
      ok: true,
      executable: launch.executable,
      version: launch.version,
      scale: launch.scale || "system",
      layout,
      keyboardFocus,
      isolatedUserData: path.dirname(preloadContract.configPath),
      preloadContract,
      singleInstance,
      screenshot: screenshotPath,
    };
    writeResult(result);
    console.log(JSON.stringify(result, null, 2));
  } finally {
    cdp?.closeWindow();
    await new Promise((resolve) => setTimeout(resolve, 250));
    cdp?.close();
  }
}

run().catch((error) => {
  writeResult({ ok: false, step: "failed", error: error.stack || error.message || String(error) });
  console.error(error);
  process.exit(1);
});
