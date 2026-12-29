const { contextBridge, ipcRenderer } = require("electron");

const startupApi = {
  getConfig: () => ipcRenderer.invoke("client:get-config"),
  probeServer: () => ipcRenderer.invoke("client:probe-server"),
  loginServer: (payload) => ipcRenderer.invoke("client:login-server", payload),
  openServer: () => ipcRenderer.invoke("client:open-server"),
  checkUpdate: () => ipcRenderer.invoke("client:check-update"),
  installUpdate: () => ipcRenderer.invoke("client:install-update"),
  saveServerUrl: (serverUrl) => ipcRenderer.invoke("client:save-server-url", serverUrl),
  resetServerUrl: () => ipcRenderer.invoke("client:reset-server-url"),
  startBackend: () => ipcRenderer.invoke("client:start-backend"),
  onUpdateProgress: (handler) => {
    const listener = (_event, payload) => handler(payload);
    ipcRenderer.on("client:update-progress", listener);
    return () => ipcRenderer.removeListener("client:update-progress", listener);
  },
};

const workbenchApi = {
  isDesktop: true,
  accountBrowserStatus: (accountIds, operatingAccountId) => ipcRenderer.invoke("client:account-browser-status", accountIds, operatingAccountId),
  openAccountBrowser: (payload) => ipcRenderer.invoke("client:open-account-browser", payload),
  testAccountBrowserProxy: (payload) => ipcRenderer.invoke("client:test-account-browser-proxy", payload),
  clearAccountBrowserData: (payload) => ipcRenderer.invoke("client:clear-account-browser-data", payload),
  auditAccountEnvironment: (payload) => ipcRenderer.invoke("client:audit-account-environment", payload),
};

// The workbench is loaded from the configured server. Do not give remote page code
// the startup shell's ability to alter local configuration or run installers.
const isStartupPage = window.location.protocol === "file:";
contextBridge.exposeInMainWorld("YunyuClient", isStartupPage ? startupApi : workbenchApi);
