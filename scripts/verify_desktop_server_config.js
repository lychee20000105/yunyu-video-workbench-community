const assert = require("assert");
const path = require("path");
const {
  clearUserServerConfigFiles,
  resolveServerCandidates,
} = require("../desktop-app/server-config");

function main() {
  const common = {
    localServerUrl: "http://127.0.0.1:8877",
    defaultPublicServerUrl: "https://workbench.example.invalid",
  };

  assert.deepEqual(resolveServerCandidates({
    ...common,
    environmentCandidates: ["https://override.example.com"],
    userConfigured: ["https://saved.example.com"],
  }), ["https://override.example.com"]);

  assert.deepEqual(resolveServerCandidates({
    ...common,
    userConfigured: ["https://saved.example.com"],
  }), ["https://saved.example.com"]);

  assert.deepEqual(resolveServerCandidates({
    ...common,
    userConfigured: ["https://192.168.1.100:8877", "https://desk.lan", "https://[fd00::1]:8877"],
    legacyConfigured: ["https://10.0.0.8:8877", "https://legacy.example.com"],
  }), ["https://workbench.example.invalid", "https://legacy.example.com"]);

  assert.deepEqual(resolveServerCandidates({
    ...common,
    userConfigured: ["https://[2606:4700::1111]"],
  }), ["https://[2606:4700::1111]"]);

  assert.deepEqual(resolveServerCandidates({
    ...common,
    localFallbackEnabled: true,
    userConfigured: ["http://192.168.1.100:8877"],
  }), ["http://192.168.1.100:8877"]);

  assert.deepEqual(resolveServerCandidates({
    ...common,
    localFallbackEnabled: true,
  }), ["http://127.0.0.1:8877", "https://workbench.example.invalid"]);

  const legacyTextConfig = path.join("/profile", "server-url.txt");
  const legacyJsonConfig = path.join("/profile", "desktop-server.json");
  const knownFiles = new Set([legacyTextConfig, legacyJsonConfig]);
  const removedFiles = [];
  const fakeFs = {
    existsSync: (filePath) => knownFiles.has(filePath),
    unlinkSync: (filePath) => {
      knownFiles.delete(filePath);
      removedFiles.push(filePath);
    },
  };
  assert.deepEqual(
    clearUserServerConfigFiles("/profile", fakeFs),
    [legacyTextConfig, legacyJsonConfig],
  );
  assert.deepEqual(removedFiles, [legacyTextConfig, legacyJsonConfig]);
  assert.deepEqual(knownFiles, new Set());

  console.log("Desktop server configuration verification passed");
}

main();
