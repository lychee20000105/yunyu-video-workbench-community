const net = require("net");

const PROXY_PROTOCOLS = new Set(["http", "https", "socks4", "socks5"]);

function cleanText(value, maxLength) {
  return String(value ?? "").trim().slice(0, maxLength);
}

function validProxyHost(value) {
  const host = cleanText(value, 253);
  if (!host || /[\s\\/@?#]/.test(host) || host.includes("..")) return "";
  if (net.isIP(host)) return host;
  if (host.startsWith("[") && host.endsWith("]") && net.isIP(host.slice(1, -1)) === 6) return host;
  if (host.length > 253 || !/^[a-zA-Z0-9](?:[a-zA-Z0-9.-]*[a-zA-Z0-9])?$/.test(host)) return "";
  return host.toLowerCase();
}

function proxyFieldsFromRules(proxyRules) {
  const raw = cleanText(proxyRules, 240);
  if (!raw) return { proxyProtocol: "direct", proxyHost: "", proxyPort: "", proxyRules: "" };
  try {
    const url = new URL(raw);
    const protocol = url.protocol.replace(/:$/, "").toLowerCase();
    const host = validProxyHost(url.hostname);
    const port = Number(url.port);
    if (!PROXY_PROTOCOLS.has(protocol) || !host || !Number.isInteger(port) || port < 1 || port > 65535 || url.username || url.password || url.pathname !== "/" || url.search || url.hash) {
      return { error: "代理地址必须是 http、https、socks4 或 socks5 协议，并包含有效主机和端口。" };
    }
    return { proxyProtocol: protocol, proxyHost: host, proxyPort: String(port), proxyRules: `${protocol}://${host}:${port}` };
  } catch {
    return { error: "代理地址格式无效。" };
  }
}

function normalizeProxyInput(payload = {}, previous = {}) {
  const hasStructuredFields = ["proxyProtocol", "proxyHost", "proxyPort"].some((key) => Object.prototype.hasOwnProperty.call(payload, key));
  if (!hasStructuredFields) return proxyFieldsFromRules(payload.proxyRules ?? previous.proxyRules ?? "");

  const protocol = cleanText(payload.proxyProtocol ?? previous.proxyProtocol ?? "direct", 12).toLowerCase();
  if (protocol === "direct") return { proxyProtocol: "direct", proxyHost: "", proxyPort: "", proxyRules: "" };
  if (!PROXY_PROTOCOLS.has(protocol)) return { error: "请选择受支持的代理协议。" };
  const host = validProxyHost(payload.proxyHost ?? previous.proxyHost ?? "");
  const rawPort = cleanText(payload.proxyPort ?? previous.proxyPort ?? "", 6);
  const port = Number(rawPort);
  if (!host || !/^\d{1,5}$/.test(rawPort) || !Number.isInteger(port) || port < 1 || port > 65535) {
    return { error: "请填写有效的代理主机和端口。" };
  }
  return { proxyProtocol: protocol, proxyHost: host, proxyPort: String(port), proxyRules: `${protocol}://${host}:${port}` };
}

module.exports = { PROXY_PROTOCOLS, normalizeProxyInput, proxyFieldsFromRules, validProxyHost };
