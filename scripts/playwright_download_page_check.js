const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { chromium } = require("playwright");

const ROOT = path.resolve(__dirname, "..");
const VIEWPORTS = [
  { width: 320, height: 740 },
  { width: 375, height: 812 },
  { width: 390, height: 844 },
  { width: 768, height: 1024 },
  { width: 1280, height: 900 },
  { width: 1920, height: 1080 },
];
const read = (file) => fs.readFileSync(path.join(ROOT, file), "utf8");
const html = read("web/download.html")
  .replace("<head>", '<head><base href="http://127.0.0.1/">')
  .replace('<link rel="stylesheet" href="/web/download.css" />', `<style>${read("web/download.css")}</style>`)
  .replace('<script src="/web/download.js" defer></script>', "")
  .replace("</body>", `<script>${read("web/download.js")}</script></body>`);

const updatePayload = (installerReady) => ({
  product: "云屿短视频工厂桌面端",
  latest_version: "1.4.64",
  installer_ready: installerReady,
  filename: installerReady ? "YunyuShortvideoFactory-Setup-1.4.64.exe" : "",
  download_url: installerReady ? "/api/desktop-client/download/latest" : "",
  size_bytes: installerReady ? 1024 * 1024 * 88 : 0,
  sha256: installerReady ? "A".repeat(64) : "",
  changelog: { title: "v1.4.64 - 修复桌面客户端下载文件名乱码", items: ["将桌面安装包下载名改为 ASCII 文件名。"] },
});

async function run() {
  const browser = await chromium.launch({ headless: true });
  const screenshots = [];
  try {
    for (const ready of [false, true]) {
      for (const viewport of VIEWPORTS) {
        const page = await browser.newPage({ viewport });
        await page.route("http://127.0.0.1/api/desktop-client/update", (route) => route.fulfill({ json: updatePayload(ready) }));
        await page.setContent(html, { waitUntil: "load" });
        await page.waitForFunction(() => document.querySelector("#version-value")?.textContent === "v1.4.64");

        const result = await page.evaluate(() => ({
          widthFits: document.documentElement.scrollWidth <= innerWidth + 1 && document.body.scrollWidth <= innerWidth + 1,
          title: document.querySelector("h1")?.innerText || "",
          label: document.querySelector("#download-label")?.textContent || "",
          disabled: document.querySelector("#download-button")?.getAttribute("aria-disabled") === "true",
          href: document.querySelector("#download-button")?.getAttribute("href") || "",
          version: document.querySelector("#version-value")?.textContent || "",
          size: document.querySelector("#size-value")?.textContent || "",
          checksumVisible: !document.querySelector("#checksum-wrap")?.hidden,
          releaseCount: document.querySelectorAll("#release-items li").length,
          downloadHeight: document.querySelector("#download-button")?.getBoundingClientRect().height || 0,
          loginHeight: document.querySelector(".login-link")?.getBoundingClientRect().height || 0,
          navDownloadHeight: document.querySelector(".nav-cta")?.getBoundingClientRect().height || 0,
          checksumLabelCenter: (() => { const rect = document.querySelector("#checksum-wrap > span")?.getBoundingClientRect(); return rect ? rect.top + rect.height / 2 : 0; })(),
          checksumButtonCenter: (() => { const rect = document.querySelector("#copy-checksum")?.getBoundingClientRect(); return rect ? rect.top + rect.height / 2 : 0; })(),
          checksumCodeTop: document.querySelector("#checksum-value")?.getBoundingClientRect().top || 0,
        }));
        assert.equal(result.widthFits, true, `${viewport.width}px page overflowed`);
        assert.match(result.title, /把内容运营工作台/);
        assert.equal(result.version, "v1.4.64");
        assert.equal(result.releaseCount, 1);
        assert.ok(result.downloadHeight >= 44, `${viewport.width}px primary download target is too short`);
        assert.ok(result.loginHeight >= 40, `${viewport.width}px login target is too short`);
        assert.ok(result.navDownloadHeight >= 40, `${viewport.width}px header download target is too short`);
        if (ready) {
          assert.equal(result.disabled, false);
          assert.equal(result.href, "/api/desktop-client/download/latest");
          assert.match(result.label, /下载 Windows 客户端/);
          assert.equal(result.checksumVisible, true);
          assert.equal(result.size, "88.0 MB");
          assert.ok(Math.abs(result.checksumButtonCenter - result.checksumLabelCenter) < 4, `${viewport.width}px checksum copy control is misaligned`);
          assert.ok(result.checksumCodeTop > result.checksumButtonCenter, `${viewport.width}px checksum must wrap below its label and copy control`);
        } else {
          assert.equal(result.disabled, true);
          assert.match(result.label, /安装包暂未就绪/);
          assert.equal(result.href, "#download");
          assert.equal(result.checksumVisible, false);
        }

        if (viewport.width === 390) {
          const output = path.join(os.tmpdir(), `yunyu-download-${ready ? "ready" : "pending"}-mobile.png`);
          await page.screenshot({ path: output, fullPage: true });
          screenshots.push(output);
        }
        await page.close();
      }
    }
  } finally {
    await browser.close();
  }
  console.log(JSON.stringify({ ok: true, viewports: VIEWPORTS.map(({ width }) => width), installerStates: ["pending", "ready"], screenshots }, null, 2));
}

run().catch((error) => { console.error(error); process.exit(1); });
