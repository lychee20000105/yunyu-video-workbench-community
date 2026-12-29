const net = require("net");
const crypto = require("crypto");

const BLOCKED_HOSTS = new Set([
  "169.254.169.254",
  "metadata.google.internal",
  "metadata.azure.internal",
  "metadata.amazonaws.com",
  "instance-data.ec2.internal",
]);

function normalizeServerUrl(value, allowInsecureLocal = false) {
  const raw = String(value || "").trim();
  if (!raw) return "";
  try {
    const url = new URL(raw);
    const hostname = String(url.hostname || "").toLowerCase().replace(/\.$/, "");
    if (!["http:", "https:"].includes(url.protocol) || !hostname) return "";
    if (url.username || url.password || url.search || url.hash) return "";
    if (url.port && (!/^\d+$/.test(url.port) || Number(url.port) < 1 || Number(url.port) > 65535)) return "";
    if (BLOCKED_HOSTS.has(hostname) || hostname.endsWith(".metadata.google.internal")) return "";
    if (url.protocol === "http:" && (!allowInsecureLocal || !isLocalServerHost(hostname))) return "";
    url.hostname = hostname;
    url.pathname = url.pathname.replace(/\/+$/, "");
    return url.toString().replace(/\/$/, "");
  } catch {
    return "";
  }
}

function isLocalServerHost(hostname) {
  const normalizedHostname = String(hostname || "")
    .toLowerCase()
    .replace(/^\[|\]$/g, "")
    .replace(/\.$/, "");
  if (
    normalizedHostname === "localhost"
    || normalizedHostname.endsWith(".local")
    || normalizedHostname.endsWith(".lan")
  ) {
    return true;
  }
  const version = net.isIP(normalizedHostname);
  if (version === 4) {
    const octets = normalizedHostname.split(".").map(Number);
    return octets[0] === 127
      || octets[0] === 10
      || (octets[0] === 172 && octets[1] >= 16 && octets[1] <= 31)
      || (octets[0] === 192 && octets[1] === 168);
  }
  if (version === 6) {
    return normalizedHostname === "::1" || normalizedHostname.startsWith("fc") || normalizedHostname.startsWith("fd");
  }
  return !normalizedHostname.includes(".");
}

function sameOriginUrl(base, candidate, allowInsecureLocal = false) {
  const normalizedBase = normalizeServerUrl(base, allowInsecureLocal);
  if (!normalizedBase) return "";
  try {
    const target = new URL(String(candidate || ""), `${normalizedBase}/`);
    if (!["http:", "https:"].includes(target.protocol)) return "";
    const baseUrl = new URL(normalizedBase);
    if (target.origin !== baseUrl.origin) return "";
    return target.toString();
  } catch {
    return "";
  }
}

function accountBrowserScope(accountId, serverUrl, allowInsecureLocal = false) {
  const account = String(accountId || "").trim();
  const normalized = normalizeServerUrl(serverUrl, allowInsecureLocal);
  if (!/^[a-zA-Z0-9_-]{1,40}$/.test(account) || !normalized) return "";
  const origin = new URL(normalized).origin;
  return crypto.createHash("sha256").update(`${origin}\n${account}`, "utf8").digest("hex").slice(0, 32);
}

module.exports = { accountBrowserScope, isLocalServerHost, normalizeServerUrl, sameOriginUrl };
