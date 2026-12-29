// Electron 探针：真实加载环境自检页并采集一次信号，用于回归验证。
const { app, BrowserWindow } = require("electron");
const path = require("path");
const { analyzeEnvironment } = require("../desktop-app/fingerprint-audit");

const PROJECT_ROOT = path.resolve(__dirname, "..");

app.whenReady().then(async () => {
  const auditWindow = new BrowserWindow({
    show: false,
    width: 1024,
    height: 720,
    webPreferences: { contextIsolation: true, nodeIntegration: false, sandbox: true, backgroundThrottling: false },
  });
  try {
    await auditWindow.loadFile(path.join(PROJECT_ROOT, "desktop-app", "fingerprint-audit.html"));
    const raw = await auditWindow.webContents.executeJavaScript("window.__yunyuCollectEnvironment()", true);
    const report = analyzeEnvironment(raw, { accountId: "probe", egress: { ip: "", source: "", error: "探针未查询公网出口" } });
    const summary = {
      schema: report.schema,
      durationMs: report.durationMs,
      canvas: Boolean(report.surface.graphics.canvas.ok),
      webgl: Boolean(report.surface.graphics.webgl.ok),
      webglRenderer: report.surface.graphics.webgl.renderer || "",
      webgpu: Boolean(report.surface.graphics.webgpu.ok),
      audio: Boolean(report.surface.media.audio.ok),
      fonts: report.surface.fonts.count,
      webrtcCandidates: report.webrtc.count,
      timeZone: report.surface.intl.timeZone || "",
      languages: report.surface.navigator.languages || [],
      screen: `${report.surface.screen.width}x${report.surface.screen.height}`,
      userAgentPrefix: String(report.surface.navigator.userAgent || "").slice(0, 48),
      findingCount: report.findings.length,
    };
    console.log(JSON.stringify(summary, null, 2));
    const missing = Object.entries({
      canvas: summary.canvas,
      webgl: summary.webgl,
      fonts: summary.fonts > 0,
      timeZone: Boolean(summary.timeZone),
      userAgentPrefix: Boolean(summary.userAgentPrefix),
    }).filter(([, available]) => !available).map(([key]) => key);
    auditWindow.destroy();
    setTimeout(() => app.exit(missing.length ? 1 : 0), 60);
    if (missing.length) console.error(`自检缺少必要信号：${missing.join(", ")}`);
  } catch (error) {
    console.error(error);
    if (!auditWindow.isDestroyed()) auditWindow.destroy();
    setTimeout(() => app.exit(1), 60);
  }
});
