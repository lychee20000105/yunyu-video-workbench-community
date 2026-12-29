const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { chromium } = require("playwright");

const ROOT = path.resolve(__dirname, "..");
const VIEWPORTS = [320, 375, 768, 1280, 1920].map((width) => ({ width, height: width < 700 ? 900 : 960 }));
const read = (file) => fs.readFileSync(path.join(ROOT, file), "utf8");
const html = read("web/home.html")
  .replace('<link rel="stylesheet" href="/web/home.css" />', `<style>${read("web/home.css")}</style>`)
  .replace('<script src="/web/home.js" defer></script>', "");

async function run() {
  const browser = await chromium.launch({ headless: true });
  const screenshots = [];
  try {
    for (const viewport of VIEWPORTS) {
      const page = await browser.newPage({ viewport });
      const errors = [];
      page.on("pageerror", (error) => errors.push(error.message));
      await page.setContent(html, { waitUntil: "load" });
      const result = await page.evaluate(() => {
        const rectHeight = (selector) => document.querySelector(selector)?.getBoundingClientRect().height || 0;
        return {
          widthFits: document.documentElement.scrollWidth <= innerWidth + 1 && document.body.scrollWidth <= innerWidth + 1,
          viewport: innerWidth,
          documentWidth: document.documentElement.scrollWidth,
          bodyWidth: document.body.scrollWidth,
          offscreen: [...document.querySelectorAll("body *")].map((element) => ({
            tag: element.tagName,
            className: typeof element.className === "string" ? element.className : "",
            left: Math.round(element.getBoundingClientRect().left),
            right: Math.round(element.getBoundingClientRect().right),
          })).filter((item) => item.right > innerWidth + 1 || item.left < -1).slice(0, 8),
          title: document.querySelector("h1")?.innerText || "",
          featureCount: document.querySelectorAll(".capability-row").length,
          workflowCount: document.querySelectorAll(".workflow-step").length,
          login: document.querySelector(".button-secondary")?.getAttribute("href"),
          download: document.querySelector(".button-primary")?.getAttribute("href"),
          headerLoginHeight: rectHeight(".login-button"),
          headerDownloadHeight: rectHeight(".header-download"),
          primaryHeight: rectHeight(".button-primary"),
          secondaryHeight: rectHeight(".button-secondary"),
          missingAnchors: ["capabilities", "workflow", "teams"].filter((id) => !document.getElementById(id)),
        };
      });
      assert.equal(result.widthFits, true, `${viewport.width}px homepage overflowed: ${JSON.stringify(result)}`);
      assert.match(result.title, /把内容从灵感/);
      assert.equal(result.featureCount, 4);
      assert.equal(result.workflowCount, 5);
      assert.equal(result.login, "/login?next=%2Fapp");
      assert.equal(result.download, "/download");
      assert.deepEqual(result.missingAnchors, []);
      for (const target of ["headerLoginHeight", "headerDownloadHeight", "primaryHeight", "secondaryHeight"]) {
        assert.ok(result[target] >= 40, `${viewport.width}px ${target} touch target is too short: ${result[target]}`);
      }
      assert.deepEqual(errors, [], `${viewport.width}px page errors: ${errors.join("; ")}`);
      if ([375, 1280].includes(viewport.width)) {
        const output = path.join(os.tmpdir(), `yunyu-home-${viewport.width}.png`);
        await page.screenshot({ path: output, fullPage: true });
        screenshots.push(output);
      }
      await page.close();
    }
  } finally {
    await browser.close();
  }
  console.log(JSON.stringify({ ok: true, viewports: VIEWPORTS.map(({ width }) => width), screenshots }, null, 2));
}

run().catch((error) => { console.error(error); process.exit(1); });
