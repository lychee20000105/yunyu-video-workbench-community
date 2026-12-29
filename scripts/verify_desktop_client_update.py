from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from yunyu_shortvideo_factory import desktop_update


os.environ.setdefault("YUNYU_PUBLIC_MODE", "1")
os.environ.setdefault("YUNYU_ADMIN_USERNAME", "admin")
os.environ.setdefault("YUNYU_ADMIN_PASSWORD", "Verify-Desktop-Client-Update-2026")
os.environ.setdefault("YUNYU_SESSION_SECRET", "verify-desktop-client-update-session-secret")
os.environ.setdefault("YUNYU_SESSION_COOKIE_SECURE", "0")

from yunyu_shortvideo_factory.app import app  # noqa: E402


def main() -> None:
    desktop_main = (Path(__file__).resolve().parents[1] / "desktop-app" / "main.js").read_text(encoding="utf-8")
    desktop_preload = (Path(__file__).resolve().parents[1] / "desktop-app" / "preload.js").read_text(encoding="utf-8")
    desktop_start = (Path(__file__).resolve().parents[1] / "desktop-app" / "renderer" / "start.html").read_text(encoding="utf-8")
    desktop_server_config = (Path(__file__).resolve().parents[1] / "desktop-app" / "server-config.js").read_text(encoding="utf-8")
    desktop_shortcut = (Path(__file__).resolve().parents[1] / "scripts" / "create_desktop_shortcut.ps1").read_text(encoding="utf-8")
    lan_shortcut = (Path(__file__).resolve().parents[1] / "scripts" / "create_lan_desktop_shortcut.ps1").read_text(encoding="utf-8")
    assert 'const LOCAL_SERVER_URL = "http://127.0.0.1:8877";' in desktop_main
    assert 'const DEFAULT_PUBLIC_SERVER_URL = "https://workbench.example.invalid";' in desktop_main
    assert "DEFAULT_LAN_SERVER_URL" not in desktop_main
    assert "KNOWN_LAN_SERVER_URLS" not in desktop_main
    assert "normalizeRemoteServerUrl(value, localServerFallbackEnabled())" in desktop_main
    assert 'const { pathToFileURL } = require("url");' in desktop_main
    assert 'return pathToFileURL(path.join(__dirname, "renderer", "start.html")).href;' in desktop_main
    assert 'return pathToFileURL(path.join(__dirname, "renderer", "offline.html")).href;' in desktop_main
    assert 'require("./server-config")' in desktop_main
    assert '"https://workbench.example.invalid"' in desktop_start
    assert "尚未配置服务端地址" in desktop_main
    assert "environmentCandidates," in desktop_main
    assert 'const userDataDir = app.getPath("userData");' in desktop_main
    assert "if (path.resolve(dir) === path.resolve(userDataDir)) continue;" in desktop_main
    assert "return resolveServerCandidates({" in desktop_main
    assert "removeLocalCandidates(configured)" in desktop_server_config
    assert '"desktop-server.json"' in desktop_server_config
    assert "clearUserServerConfigFiles(app.getPath(\"userData\"))" in desktop_main
    assert 'ipcMain.handle("client:start-backend"' in desktop_main
    assert 'mainWindow.loadURL(new URL("/app", probe.serverUrl).toString())' in desktop_main
    assert 'startBackend: () => ipcRenderer.invoke("client:start-backend")' in desktop_preload
    assert 'const isStartupPage = window.location.protocol === "file:";' in desktop_preload
    assert 'const workbenchApi = {' in desktop_preload
    assert 'isStartupPage ? startupApi : workbenchApi' in desktop_preload
    assert 'function requireStartupRenderer(event)' in desktop_main
    assert 'function requireWorkbenchRenderer(event)' in desktop_main
    assert 'requireStartupRenderer(event);' in desktop_main
    assert 'ipcMain.handle("client:account-browser-status", async (event, accountIds = [], operatingAccountId = "") => {' in desktop_main
    assert 'ipcMain.handle("client:open-account-browser", async (event, payload = {}) => {' in desktop_main
    assert 'ipcMain.handle("client:audit-account-environment", async (event, payload = {}) => {' in desktop_main
    assert 'async function auditAccountEnvironment(payload = {})' in desktop_main
    assert 'auditAccountEnvironment: (payload) => ipcRenderer.invoke("client:audit-account-environment", payload)' in desktop_preload
    assert desktop_main.count('requireWorkbenchRenderer(event);') >= 5
    assert 'id="startBackendBtn"' not in desktop_start
    assert 'if (!result.ok && autoStart)' in desktop_start
    assert 'const anonymousReady = startup.ok === true && startup.authenticated === false && !Array.isArray(startup.checks);' in desktop_main
    assert 'if (!authenticatedStartup && !anonymousReady)' in desktop_main
    assert 'window.YunyuClient.startBackend()' in desktop_start
    assert 'id="loginCard"' in desktop_start
    assert 'window.YunyuClient.loginServer' in desktop_start
    assert 'if (initial.ok) setTimeout(openServer, 250);' not in desktop_start
    assert 'data-od-id="desktop-announcement-panel"' not in desktop_start
    assert 'id="checkSummary"' in desktop_start
    assert '通过 ${passed}/${total} 项检测' in desktop_start
    assert 'id="detailsBtn"' in desktop_start
    assert 'id="detailsModal"' in desktop_start
    assert 'id="startupChecks"' in desktop_start
    assert desktop_start.index('id="loginCard"') < desktop_start.index('id="detailsModal"')
    assert 'id="settingsModal"' in desktop_start
    assert 'dist\\desktop-client\\win-unpacked\\YunyuShortvideoFactory.exe' in desktop_shortcut
    assert '$shortcut.TargetPath = $client' in desktop_shortcut
    assert 'dist\\launcher\\YunyuShortvideoFactory.exe' not in desktop_shortcut
    assert '$shortcut.TargetPath = $client' in lan_shortcut
    assert 'dist\\launcher\\YunyuShortvideoFactory.exe' not in lan_shortcut

    client = TestClient(app)

    home = client.get("/")
    assert home.status_code == 200, home.text
    assert "云屿短视频工厂" in home.text and "下载 Windows 客户端" in home.text
    assert "/web/home.css" in home.text and "/web/home.js" in home.text
    assert client.get("/app", follow_redirects=False).status_code == 303
    assert client.get("/web/home.css").status_code == 200
    assert client.get("/web/home.js").status_code == 200

    status = client.get("/api/auth/status")
    assert status.status_code == 200, status.text
    assert status.json()["authenticated"] is False

    update = client.get("/api/desktop-client/update?current=0.0.0")
    assert update.status_code == 200, update.text
    payload = update.json()
    assert payload["product"] == "云屿短视频工厂桌面端", payload
    assert payload["latest_version"], payload
    assert payload["current_version"] == "0.0.0", payload
    assert payload["update_available"] is True, payload
    assert payload["auto_update_supported"] is True, payload
    assert payload["install_mode"] == "silent_replace_restart", payload
    assert payload["installer_args_template"] == ["/S", "/D={install_dir}"], payload
    assert "sha256" in payload, payload
    assert "size_bytes" in payload, payload
    if payload["installer_ready"]:
        assert payload["filename"].startswith("YunyuShortvideoFactory-Setup-"), payload
        assert all(ord(char) < 128 for char in payload["filename"]), payload
    assert payload["platform"] == "windows", payload
    assert payload["architecture"] == "x64", payload
    assert "requirements" in payload, payload
    assert "changelog" in payload, payload
    assert payload["changelog"]["items"], payload
    assert all("部署状态" not in item and "待本地" not in item for item in payload["changelog"]["items"]), payload

    with patch.object(desktop_update, "find_latest_installer", return_value=None):
        pending_payload = client.get("/api/desktop-client/update").json()
    assert pending_payload["installer_ready"] is False, pending_payload
    assert not pending_payload["filename"] and not pending_payload["download_url"], pending_payload

    download_page = client.get("/download")
    assert download_page.status_code == 200, download_page.text
    assert 'id="download-button"' in download_page.text
    assert 'href="#download"' in download_page.text
    assert "/web/download.css" in download_page.text
    assert "/web/download.js" in download_page.text
    for asset in ("/web/download.css", "/web/download.js", "/web/favicon.svg"):
        response = client.get(asset)
        assert response.status_code == 200, (asset, response.status_code)
    # The public page exposes only its own assets; the authenticated SPA stays gated.
    assert client.get("/web/assets/app.js", follow_redirects=False).status_code == 303
    login_page = client.get("/login")
    assert login_page.status_code == 200 and 'name="next" value="/app"' in login_page.text
    assert 'class="download-cta" href="/download"' in login_page.text
    if payload["installer_ready"]:
        assert payload["download_url"] == "/api/desktop-client/download/latest", payload
        latest = client.get(payload["download_url"])
        assert latest.status_code == 200, latest.text
        disposition = latest.headers.get("content-disposition", "")
        assert (
            'filename="YunyuShortvideoFactory-Setup-' in disposition
            or "filename*=utf-8''YunyuShortvideoFactory-Setup-" in disposition
        ), latest.headers

    missing = client.get("/api/desktop-client/download/not-exists.exe")
    assert missing.status_code == 404, missing.text

    if not payload["installer_ready"]:
        assert not payload["download_url"], payload
        assert not payload["filename"], payload

    blocked = client.get("/api/monitor")
    assert blocked.status_code == 401, blocked.text

    print("OK")


if __name__ == "__main__":
    main()
