const WEBRTC_POLICIES = new Set([
  "disable_non_proxied_udp",
  "default_public_interface_only",
]);

const DEFAULT_ACCOUNT_ENVIRONMENT = Object.freeze({
  profile: "strict",
  webRtcPolicy: "disable_non_proxied_udp",
  denyPermissions: true,
  signals: "native",
});

function cleanText(value, maxLength = 80) {
  return String(value ?? "").trim().slice(0, maxLength);
}

function normalizeAccountEnvironment(payload = {}, previous = {}) {
  const hasProfile = Object.prototype.hasOwnProperty.call(payload, "environmentProfile");
  const hasPolicy = Object.prototype.hasOwnProperty.call(payload, "webRtcPolicy");
  const requestedProfile = cleanText(hasProfile ? payload.environmentProfile : (previous.environmentProfile ?? DEFAULT_ACCOUNT_ENVIRONMENT.profile), 20).toLowerCase();
  const profile = requestedProfile === "balanced" ? "balanced" : "strict";
  const requestedPolicy = cleanText(
    hasPolicy ? payload.webRtcPolicy : (hasProfile ? "" : (previous.webRtcPolicy ?? "")),
    60,
  ).toLowerCase();
  const webRtcPolicy = WEBRTC_POLICIES.has(requestedPolicy)
    ? requestedPolicy
    : (profile === "balanced" ? "default_public_interface_only" : DEFAULT_ACCOUNT_ENVIRONMENT.webRtcPolicy);

  return {
    environmentProfile: profile,
    webRtcPolicy,
    denyPermissions: true,
    signals: DEFAULT_ACCOUNT_ENVIRONMENT.signals,
  };
}

function permissionAllowed(permission) {
  // Publishing pages do not need ambient device, location, notification, or
  // clipboard-read permissions. Denying them reduces cross-account leakage.
  return permission === "clipboard-sanitized-write";
}

function configureAccountSession(accountSession) {
  accountSession.setPermissionCheckHandler((_webContents, permission) => permissionAllowed(permission));
  accountSession.setPermissionRequestHandler((_webContents, permission, callback) => {
    callback(permissionAllowed(permission));
  });
  return accountSession;
}

function applyWebRtcPolicy(webContents, environment = DEFAULT_ACCOUNT_ENVIRONMENT) {
  const policy = WEBRTC_POLICIES.has(environment.webRtcPolicy)
    ? environment.webRtcPolicy
    : DEFAULT_ACCOUNT_ENVIRONMENT.webRtcPolicy;
  if (webContents && typeof webContents.setWebRTCIPHandlingPolicy === "function") {
    webContents.setWebRTCIPHandlingPolicy(policy);
  }
  return policy;
}

module.exports = {
  DEFAULT_ACCOUNT_ENVIRONMENT,
  WEBRTC_POLICIES,
  applyWebRtcPolicy,
  configureAccountSession,
  normalizeAccountEnvironment,
  permissionAllowed,
};
