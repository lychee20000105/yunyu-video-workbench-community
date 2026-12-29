const net = require("net");
const path = require("path");

// 免注册、无密钥的出口 IP 查询服务。只用于确认当前账号环境的公网出口。
const EGRESS_PROBE_URLS = [
  "https://api.ipify.org?format=json",
  "https://ipv4.icanhazip.com/",
];
const AUDIT_SCHEMA = "yunyu.environment-audit/1";
const FONT_NOTICE_THRESHOLD = 80;

function auditPagePath() {
  return path.join(__dirname, "fingerprint-audit.html");
}

function normalizeAddressToken(value) {
  const text = String(value === null || value === undefined ? "" : value).replace(/<[^>]*>/g, " ").trim();
  if (!text) return "";
  const token = text.split(/\s+/).find((part) => net.isIP(part.replace(/^\[|\]$/g, "")) !== 0);
  return token ? token.replace(/^\[|\]$/g, "") : "";
}

function extractIp(payload) {
  const text = String(payload === null || payload === undefined ? "" : payload).trim();
  if (!text) return "";
  try {
    const parsed = JSON.parse(text);
    const value = typeof parsed === "string" ? parsed : String(parsed && parsed.ip ? parsed.ip : "");
    const fromJson = normalizeAddressToken(value);
    if (fromJson) return fromJson;
  } catch (error) {
    // 供应商有时返回纯文本，继续按文本解析。
  }
  return normalizeAddressToken(text);
}

function classifyAddress(value) {
  const text = String(value || "").trim().replace(/^\[|\]$/g, "");
  if (!text) return "empty";
  if (/\.local$/i.test(text)) return "mdns";
  const family = net.isIP(text);
  if (family === 4) {
    const [first, second] = text.split(".").map(Number);
    if (first === 127) return "loopback";
    if (first === 10) return "private";
    if (first === 172 && second >= 16 && second <= 31) return "private";
    if (first === 192 && second === 168) return "private";
    if (first === 169 && second === 254) return "link-local";
    if (first === 100 && second >= 64 && second <= 127) return "carrier-grade-nat";
    if (first === 0) return "unspecified";
    return "public";
  }
  if (family === 6) {
    const lower = text.toLowerCase();
    if (lower === "::1") return "loopback";
    if (lower.startsWith("fe80:")) return "link-local";
    if (lower.startsWith("fc") || lower.startsWith("fd")) return "private";
    return "public";
  }
  return "unknown";
}

function summarizeIceCandidates(candidates) {
  const list = Array.from(new Set((Array.isArray(candidates) ? candidates : [])
    .map((item) => String(item || "").trim())
    .filter(Boolean)))
    .slice(0, 40);
  const types = new Set();
  const addresses = [];
  for (const candidate of list) {
    const parts = candidate.split(/\s+/);
    const typeIndex = parts.indexOf("typ");
    const type = typeIndex >= 0 ? String(parts[typeIndex + 1] || "").toLowerCase() : "";
    if (type) types.add(type);
    const address = typeIndex >= 2 ? parts[typeIndex - 2] : "";
    if (address) addresses.push({ address, kind: classifyAddress(address) });
  }
  return {
    count: list.length,
    types: Array.from(types).sort(),
    addresses,
    exposesPublic: addresses.some((item) => item.kind === "public"),
    exposesPrivate: addresses.some((item) => item.kind === "private" || item.kind === "carrier-grade-nat"),
    exposesLocal: addresses.some((item) => item.kind === "loopback" || item.kind === "link-local"),
    maskedAsMdns: list.length > 0 && addresses.every((item) => item.kind === "mdns"),
  };
}

function pushFinding(findings, level, code, title, detail) {
  findings.push({ level, code, title, detail });
}

function analyzeEnvironment(raw = {}, context = {}) {
  const source = raw && typeof raw === "object" ? raw : {};
  const surface = source.surface && typeof source.surface === "object" ? source.surface : {};
  const navigatorSignals = surface.navigator || {};
  const graphics = surface.graphics || {};
  const media = surface.media || {};
  const fonts = surface.fonts || {};
  const intl = surface.intl || {};
  const egress = context.egress || {};
  const detectedFonts = Array.isArray(fonts.detected) ? fonts.detected.map(String) : [];
  const webrtc = summarizeIceCandidates(source.network && source.network.iceCandidates);
  const findings = [];

  if (webrtc.exposesPublic) {
    const exposed = webrtc.addresses.filter((item) => item.kind === "public").map((item) => item.address).join("、");
    pushFinding(findings, "warn", "webrtc-public", "WebRTC 泄漏了公网地址",
      `ICE 候选中出现可直接路由的公网地址（${exposed}）。这类连接不经过浏览器代理，外部网站可以借此读到你的真实公网 IP。`);
  }
  if (webrtc.exposesPrivate || webrtc.exposesLocal) {
    pushFinding(findings, "warn", "webrtc-internal", "WebRTC 泄漏了内网地址",
      "ICE 候选中出现内网或回环地址，同一网络下的网站可以借这些地址推断你这台机器的局域网位置。");
  }
  if (webrtc.maskedAsMdns) {
    pushFinding(findings, "info", "webrtc-mdns", "WebRTC 未泄漏内网地址",
      "候选地址已被浏览器的 mDNS 混淆机制替换为随机主机名，没有暴露真实内网 IP。");
  }
  if (!webrtc.count) {
    pushFinding(findings, "info", "webrtc-empty", "没有收集到 WebRTC 候选地址",
      String((source.network && source.network.iceNote) || "当前网络下没有可用候选，或 WebRTC 已被策略关闭。"));
  }

  if (egress.ip) {
    pushFinding(findings, "info", "egress-ok", `出口 IP：${egress.ip}`,
      `通过 ${egress.source || "外部查询服务"} 读取。${context.proxyRules ? "当前账号使用已配置的代理出口。" : "当前账号为直连出口。"}`);
  } else {
    pushFinding(findings, "warn", "egress-failed", "公网出口检测失败",
      String(egress.error || "无法通过当前网络出口访问外部查询服务，请检查代理配置。"));
  }

  if (graphics.canvas && graphics.canvas.ok) {
    pushFinding(findings, "info", "canvas-readable", "Canvas 可被网站读取",
      `已生成稳定指纹 ${graphics.canvas.hash}。这是浏览器默认行为，用于图形渲染与文字抗锯齿。`);
  } else {
    pushFinding(findings, "info", "canvas-blocked", "Canvas 读取被拦截",
      String((graphics.canvas && graphics.canvas.reason) || "网站无法通过 Canvas 读取到稳定指纹。"));
  }

  if (graphics.webgl && graphics.webgl.ok) {
    pushFinding(findings, "info", "webgl-readable", "WebGL 暴露显卡信息",
      `${graphics.webgl.vendor || "未知厂商"} / ${graphics.webgl.renderer || "未知型号"}。显卡型号是很强的识别信号，且由硬件决定。`);
  }

  if (detectedFonts.length >= FONT_NOTICE_THRESHOLD) {
    pushFinding(findings, "warn", "fonts-many", `本机字体数量偏多（${detectedFonts.length} 种）`,
      "字体枚举是识别度很高的信号，安装的字体越多，这台机器越容易被单独区分出来。");
  } else if (detectedFonts.length) {
    pushFinding(findings, "info", "fonts-normal", `检测到 ${detectedFonts.length} 种系统字体`,
      "数量处于常见区间，字体信号没有明显异常。");
  }

  pushFinding(findings, "info", "locale-exposed",
    `系统时区 ${intl.timeZone || "未知"}，浏览器语言 ${navigatorSignals.language || "未知"}`,
    "时区和语言由操作系统与浏览器设置决定，网络代理不会改变它们，因此仍然会暴露这台机器的地区属性。");

  const screen = surface.screen || {};
  if (screen.width && screen.height) {
    pushFinding(findings, "info", "screen-exposed",
      `屏幕 ${screen.width}×${screen.height}，缩放 ${screen.devicePixelRatio || 1}×`,
      "分辨率和缩放比例随本机显示器变化，属于稳定环境信号。");
  }

  const audio = media.audio || {};
  const voices = media.voices || {};
  if (audio.ok || voices.count) {
    pushFinding(findings, "info", "media-exposed", "音频与语音环境可被读取",
      `音频指纹${audio.ok ? ` ${audio.hash}` : "不可用"}；系统语音 ${Number(voices.count || 0)} 条。两者都会随本机音频栈变化。`);
  }

  if (graphics.webgpu && graphics.webgpu.ok) {
    pushFinding(findings, "info", "webgpu-readable", "WebGPU 暴露适配器信息",
      `${graphics.webgpu.vendor || "未知厂商"} ${graphics.webgpu.architecture || ""}`.trim() + "。新版浏览器已经可以通过 WebGPU 读取显卡标识。");
  }

  return {
    schema: AUDIT_SCHEMA,
    collectedAt: typeof source.collectedAt === "string" && source.collectedAt ? source.collectedAt : new Date().toISOString(),
    durationMs: Number(source.durationMs || 0),
    accountId: String(context.accountId || ""),
    accountName: String(context.accountName || ""),
    platform: String(context.platform || ""),
    proxyRules: String(context.proxyRules || ""),
    environment: context.environment && typeof context.environment === "object" ? context.environment : {},
    egress: {
      ip: String(egress.ip || ""),
      source: String(egress.source || ""),
      checkedAt: String(egress.checkedAt || ""),
      error: String(egress.error || ""),
    },
    webrtc,
    capabilities: [
      { key: "canvas", label: "Canvas", readable: Boolean(graphics.canvas && graphics.canvas.ok) },
      { key: "webgl", label: "WebGL", readable: Boolean(graphics.webgl && graphics.webgl.ok) },
      { key: "webgpu", label: "WebGPU", readable: Boolean(graphics.webgpu && graphics.webgpu.ok) },
      { key: "audio", label: "音频", readable: Boolean(audio.ok) },
      { key: "fonts", label: "字体", readable: detectedFonts.length > 0, extra: `${detectedFonts.length} 种` },
      { key: "webrtc", label: "WebRTC", readable: webrtc.count > 0, extra: webrtc.count ? `${webrtc.count} 条候选` : "无候选" },
    ],
    findings,
    surface: {
      navigator: navigatorSignals,
      userAgentData: source.userAgentData || { available: false },
      screen,
      viewport: surface.viewport || {},
      intl,
      css: surface.css || {},
      plugins: surface.plugins || {},
      storage: surface.storage || {},
      permissions: surface.permissions || {},
      connection: surface.connection || {},
      runtime: surface.runtime || {},
      graphics: {
        canvas: graphics.canvas || {},
        webgl: graphics.webgl || {},
        webgpu: graphics.webgpu || {},
      },
      media: { audio, voices },
      fonts: { count: detectedFonts.length, probed: Number(fonts.probed || 0), detected: detectedFonts },
    },
    network: { iceNote: String((source.network && source.network.iceNote) || "") },
    notes: [
      "本次自检只读取浏览器对外暴露的公开信号，不修改 Canvas、WebGL、字体、时区、语言或其他指纹参数。",
      `当前 WebRTC 策略：${context.environment?.webRtcPolicy || "未配置"}；权限策略：拒绝环境权限请求。`,
      "结果只在本机生成，不从服务器上传或下载任何指纹数据。",
      "这里列出的项目都是普通网页同样能读到的信息，用于判断这台机器的隐私暴露面。",
    ],
  };
}

module.exports = {
  AUDIT_SCHEMA,
  EGRESS_PROBE_URLS,
  FONT_NOTICE_THRESHOLD,
  analyzeEnvironment,
  auditPagePath,
  classifyAddress,
  extractIp,
  summarizeIceCandidates,
};
