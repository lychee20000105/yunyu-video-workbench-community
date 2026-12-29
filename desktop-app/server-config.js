const fs = require("fs");
const path = require("path");
const { isLocalServerHost, normalizeServerUrl } = require("./server-security");

const SERVER_CONFIG_FILENAMES = ["server-url.txt", "desktop-server.json"];

function unique(values) {
  return Array.from(new Set(values));
}

function normalizedCandidates(values, allowLocal) {
  return unique(
    values
      .map((value) => normalizeServerUrl(value, allowLocal))
      .filter(Boolean)
  );
}

function removeLocalCandidates(values) {
  return values.filter((value) => !isLocalServerHost(new URL(value).hostname));
}

function resolveServerCandidates({
  environmentCandidates = [],
  userConfigured = [],
  legacyConfigured = [],
  localFallbackEnabled = false,
  localServerUrl,
  defaultPublicServerUrl,
}) {
  const environment = normalizedCandidates(environmentCandidates, localFallbackEnabled);
  if (environment.length) return environment;

  const configured = normalizedCandidates(userConfigured, localFallbackEnabled);
  const saved = localFallbackEnabled ? configured : removeLocalCandidates(configured);
  if (saved.length) return saved;

  const legacy = normalizedCandidates(legacyConfigured, localFallbackEnabled);
  const legacyFallback = localFallbackEnabled ? legacy : removeLocalCandidates(legacy);
  const defaults = localFallbackEnabled
    ? [localServerUrl, defaultPublicServerUrl, ...legacyFallback]
    : [defaultPublicServerUrl, ...legacyFallback];
  return normalizedCandidates(defaults, localFallbackEnabled);
}

function clearUserServerConfigFiles(userDataDir, fileSystem = fs) {
  const removed = [];
  for (const filename of SERVER_CONFIG_FILENAMES) {
    const filePath = path.join(userDataDir, filename);
    if (!fileSystem.existsSync(filePath)) continue;
    fileSystem.unlinkSync(filePath);
    removed.push(filePath);
  }
  return removed;
}

module.exports = {
  SERVER_CONFIG_FILENAMES,
  clearUserServerConfigFiles,
  resolveServerCandidates,
};
