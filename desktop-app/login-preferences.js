const fs = require("fs");
const path = require("path");

// Only a display name and opt-in flag are stored here. Authentication stays in
// Electron's cookie store, under the existing version-independent userData path.
function readLoginPreferences(userData, serverUrl) {
  try {
    const origin = new URL(serverUrl).origin;
    const records = JSON.parse(fs.readFileSync(path.join(userData, "login-preferences.json"), "utf8"));
    const value = records[origin];
    return { username: typeof value?.username === "string" ? value.username.slice(0, 254) : "", remember: value?.remember !== false };
  } catch { return { username: "", remember: true }; }
}

function saveLoginPreferences(userData, serverUrl, username, remember) {
  const origin = new URL(serverUrl).origin;
  let records = {};
  try { records = JSON.parse(fs.readFileSync(path.join(userData, "login-preferences.json"), "utf8")); } catch {}
  if (!records || typeof records !== "object" || Array.isArray(records)) records = {};
  const entries = Object.entries(records).filter(([key, value]) => key !== origin && typeof value?.username === "string").slice(-9)
    .map(([key, value]) => [key, { username: value.username.slice(0, 254), remember: value.remember !== false }]);
  const value = { username: remember ? String(username || "").trim().slice(0, 254) : "", remember: Boolean(remember) };
  const next = Object.fromEntries([...entries, [origin, value]]);
  fs.mkdirSync(userData, { recursive: true });
  const target = path.join(userData, "login-preferences.json");
  fs.writeFileSync(target + ".tmp", JSON.stringify(next, null, 2), { encoding: "utf8", mode: 0o600 });
  fs.renameSync(target + ".tmp", target);
}

module.exports = { readLoginPreferences, saveLoginPreferences };
