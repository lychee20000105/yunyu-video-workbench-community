const button = document.getElementById("download-button");
const label = document.getElementById("download-label");
const detail = document.getElementById("download-detail");
const status = document.getElementById("download-status");
const version = document.getElementById("version-value");
const size = document.getElementById("size-value");
const releaseTitle = document.getElementById("release-title");
const releaseItems = document.getElementById("release-items");
const checksumWrap = document.getElementById("checksum-wrap");
const checksumValue = document.getElementById("checksum-value");
const copyButton = document.getElementById("copy-checksum");

function formatSize(bytes) {
  const value = Number(bytes);
  if (!Number.isFinite(value) || value <= 0) return "—";
  return value >= 1024 ** 3
    ? `${(value / 1024 ** 3).toFixed(2)} GB`
    : `${(value / 1024 ** 2).toFixed(1)} MB`;
}

function showRelease(changelog) {
  releaseTitle.textContent = changelog?.title || "版本更新说明";
  const items = Array.isArray(changelog?.items) ? changelog.items : [];
  releaseItems.replaceChildren();
  for (const item of items) {
    const row = document.createElement("li");
    row.textContent = String(item);
    releaseItems.append(row);
  }
  if (!items.length) {
    const row = document.createElement("li");
    row.textContent = "此版本暂无单独更新说明。";
    releaseItems.append(row);
  }
}

async function loadRelease() {
  try {
    const response = await fetch("/api/desktop-client/update", { cache: "no-store" });
    if (!response.ok) throw new Error(`版本信息暂不可用（${response.status}）`);
    const data = await response.json();
    const currentVersion = String(data.latest_version || "").trim();
    version.textContent = currentVersion ? `v${currentVersion}` : "未知";
    size.textContent = formatSize(data.size_bytes);
    showRelease(data.changelog);

    if (data.installer_ready && data.download_url) {
      button.href = data.download_url;
      button.classList.remove("is-disabled");
      button.removeAttribute("aria-disabled");
      button.setAttribute("download", data.filename || "");
      label.textContent = "下载 Windows 客户端";
      detail.textContent = `v${currentVersion} · ${formatSize(data.size_bytes)}`;
      status.textContent = data.filename ? `安装包：${data.filename}` : "安装包已准备就绪。";
      if (data.sha256) {
        checksumValue.textContent = String(data.sha256);
        checksumWrap.hidden = false;
      }
      return;
    }

    label.textContent = "安装包暂未就绪";
    detail.textContent = currentVersion ? `当前版本 v${currentVersion}` : "Windows 10 / 11 · 64 位";
    status.textContent = "客户端安装包正在准备中，请稍后再来下载；你仍可先登录网页工作台。";
  } catch (error) {
    version.textContent = "暂不可用";
    size.textContent = "—";
    label.textContent = "暂时无法检查下载";
    detail.textContent = "请稍后刷新此页面";
    status.textContent = error instanceof Error ? error.message : "版本信息暂不可用，请稍后重试。";
    status.classList.add("error");
    showRelease(null);
  }
}

copyButton.addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(checksumValue.textContent || "");
    copyButton.textContent = "已复制";
    window.setTimeout(() => { copyButton.textContent = "复制"; }, 1400);
  } catch {
    copyButton.textContent = "复制失败";
  }
});

loadRelease();
