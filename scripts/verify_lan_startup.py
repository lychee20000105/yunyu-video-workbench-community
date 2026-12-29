from __future__ import annotations

import os
import json
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import requests


ROOT = Path(__file__).resolve().parents[1]
TMP = ROOT / "tmp" / "verify_lan_startup"
BASE = "http://127.0.0.1:8791"
VERIFY_LIBRARY = TMP / "shared_library"
ADMIN_PASSWORD = "verify-lan-owner-password"
EMPLOYEE_PHONE = "13900000001"
CSRF_HEADER = "X-Yunyu-CSRF"
ORIGIN = BASE


def main() -> None:
    shutil.rmtree(TMP, ignore_errors=True)
    TMP.mkdir(parents=True, exist_ok=True)

    verify_powershell_prepare()
    verify_powershell_library_fallback()
    verify_python_library_fallback()
    verify_powershell_auto_port_fallback()
    verify_lan_login_server()
    shutil.rmtree(TMP, ignore_errors=True)
    print("OK")


def verify_powershell_prepare() -> None:
    script = ROOT / "scripts" / "start_lan.ps1"
    result = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script),
            "-PrepareOnly",
            "-Port",
            "8791",
            "-ConfigPath",
            str(TMP / "lan_startup.env.json"),
            "-AdminPasswordForSetup",
            ADMIN_PASSWORD,
        ],
        cwd=str(ROOT),
        env={**os.environ, "YUNYU_LIBRARY_ROOT": str(VERIFY_LIBRARY)},
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        timeout=120,
    )
    combined = f"{result.stdout}\n{result.stderr}"
    assert result.returncode == 0, combined
    assert "Login username: admin" in combined, combined
    assert "Admin password is saved locally" in combined, combined
    assert (TMP / "lan_startup.env.json").exists()
    config = json.loads((TMP / "lan_startup.env.json").read_text(encoding="utf-8-sig"))
    assert config.get("admin_password_encrypted"), config
    assert config.get("session_secret_encrypted"), config
    assert "admin_password" not in config, config
    assert "session_secret" not in config, config
    note = (TMP / "lan_admin_login.txt").read_text(encoding="utf-8")
    assert ADMIN_PASSWORD not in note
    assert "Protected by Windows DPAPI" in note
    verify_powershell_plaintext_session_secret_migration()


def verify_powershell_plaintext_session_secret_migration() -> None:
    config_path = TMP / "legacy_lan_startup.env.json"
    config_path.write_text(
        json.dumps(
            {
                "admin_username": "admin",
                "admin_password": ADMIN_PASSWORD,
                "session_secret": "legacy-session-secret-for-migration-only",
            }
        ),
        encoding="utf-8",
    )
    result = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(ROOT / "scripts" / "start_lan.ps1"),
            "-PrepareOnly",
            "-Port",
            "8791",
            "-ConfigPath",
            str(config_path),
        ],
        cwd=str(ROOT),
        env={**os.environ, "YUNYU_LIBRARY_ROOT": str(VERIFY_LIBRARY)},
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        timeout=120,
    )
    assert result.returncode == 0, f"{result.stdout}\n{result.stderr}"
    config = json.loads(config_path.read_text(encoding="utf-8-sig"))
    assert config.get("admin_password_encrypted"), config
    assert config.get("session_secret_encrypted"), config
    assert "admin_password" not in config and "session_secret" not in config, config


def verify_powershell_library_fallback() -> None:
    blocked = TMP / "blocked_library"
    blocked.write_text("not a directory", encoding="utf-8")
    script = ROOT / "scripts" / "start_lan.ps1"
    result = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script),
            "-PrepareOnly",
            "-Port",
            "8791",
            "-ConfigPath",
            str(TMP / "lan_startup_fallback_library.env.json"),
            "-AdminPasswordForSetup",
            ADMIN_PASSWORD,
        ],
        cwd=str(ROOT),
        env={**os.environ, "YUNYU_LIBRARY_ROOT": str(blocked)},
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        timeout=120,
    )
    combined = f"{result.stdout}\n{result.stderr}"
    assert result.returncode == 0, combined
    assert "Using the local project library" in combined, combined
    assert f"Library root: {ROOT}" in combined, combined


def verify_python_library_fallback() -> None:
    blocked = TMP / "blocked_python_library"
    blocked.write_text("not a directory", encoding="utf-8")
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "from yunyu_shortvideo_factory.paths import LIBRARY_ROOT, ROOT; assert LIBRARY_ROOT == ROOT",
        ],
        cwd=str(ROOT),
        env={**os.environ, "YUNYU_LIBRARY_ROOT": str(blocked)},
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        timeout=30,
    )
    assert result.returncode == 0, f"{result.stdout}\n{result.stderr}"


def verify_powershell_auto_port_fallback() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), PlainOccupiedHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    occupied_port = int(server.server_address[1])
    try:
        script = ROOT / "scripts" / "start_lan.ps1"
        result = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(script),
                "-PrepareOnly",
                "-Port",
                str(occupied_port),
                "-ConfigPath",
                str(TMP / "lan_startup_fallback.env.json"),
                "-AdminPasswordForSetup",
                ADMIN_PASSWORD,
            ],
            cwd=str(ROOT),
            env={**os.environ, "YUNYU_LIBRARY_ROOT": str(VERIFY_LIBRARY)},
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            timeout=120,
        )
        combined = f"{result.stdout}\n{result.stderr}"
        assert result.returncode == 0, combined
        assert f"Port {occupied_port} is occupied by another service" in combined, combined
        assert f"Local URL: http://127.0.0.1:{occupied_port}" not in combined, combined
        assert "switched to http://127.0.0.1:" in combined, combined
    finally:
        server.shutdown()


def verify_lan_login_server() -> None:
    log_path = TMP / "server.log"
    env = os.environ.copy()
    env.update(
        {
            "YUNYU_PUBLIC_MODE": "1",
            "YUNYU_ENABLE_DOCS": "0",
            "YUNYU_SESSION_COOKIE_SECURE": "0",
            "YUNYU_SESSION_SECRET": "verify-lan-session-secret-32-chars",
            "YUNYU_ADMIN_USERNAME": "admin",
            "YUNYU_ADMIN_PASSWORD": ADMIN_PASSWORD,
            "YUNYU_TRUSTED_HOSTS": "127.0.0.1,localhost,192.168.10.88,testserver",
            "YUNYU_LIBRARY_ROOT": str(VERIFY_LIBRARY),
            "YUNYU_PROJECTS_PATH": str(TMP / "projects.json"),
            "YUNYU_USERS_PATH": str(TMP / "users.json"),
            "YUNYU_CREDITS_PATH": str(TMP / "credits.json"),
            "YUNYU_REVOKED_SESSIONS_PATH": str(TMP / "revoked_sessions.json"),
        }
    )
    with log_path.open("w", encoding="utf-8") as log:
        proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "yunyu_shortvideo_factory.app:app",
                "--host",
                "127.0.0.1",
                "--port",
                "8791",
            ],
            cwd=str(ROOT),
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            wait_for_server(proc)
            admin = requests.Session()
            employee = requests.Session()

            response = admin.get(f"{BASE}/api/auth/status", timeout=10)
            assert response.status_code == 200, response.text
            assert response.json()["public_mode"] is True
            assert response.json()["authenticated"] is False

            response = admin.get(f"{BASE}/", allow_redirects=False, timeout=10)
            assert response.status_code == 200, response.text
            assert "云屿短视频工厂" in response.text

            response = admin.get(f"{BASE}/app", allow_redirects=False, timeout=10)
            assert response.status_code in {302, 303, 307}, response.text
            assert "/login" in response.headers.get("location", "").lower()

            response = admin.get(f"{BASE}/api/monitor", timeout=10)
            assert response.status_code == 401, response.text

            admin_csrf = login(admin, "admin", ADMIN_PASSWORD)
            response = admin.get(f"{BASE}/api/monitor", timeout=10)
            assert response.status_code == 200, response.text
            assert response.json()["public_mode"] is True

            response = admin.post(
                f"{BASE}/api/users",
                json={
                    "username": EMPLOYEE_PHONE,
                    "phone": EMPLOYEE_PHONE,
                    "display_name": "Employee 01",
                    "role": "user",
                    "initial_credits": 10,
                },
                headers={CSRF_HEADER: admin_csrf},
                timeout=10,
            )
            assert response.status_code == 200, response.text
            employee_password = str(response.json().get("temporary_password") or "")
            assert employee_password and employee_password != EMPLOYEE_PHONE[-4:], response.text

            user_csrf = login(employee, EMPLOYEE_PHONE, employee_password)
            response = employee.get(f"{BASE}/api/auth/status", timeout=10)
            assert response.status_code == 200, response.text
            assert response.json()["user"]["role"] == "user"
            assert user_csrf

            response = employee.get(f"{BASE}/api/monitor", timeout=10)
            assert response.status_code == 403, response.text
            response = employee.get(f"{BASE}/api/users", timeout=10)
            assert response.status_code == 403, response.text
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=10)


def login(session: requests.Session, username: str, password: str) -> str:
    response = session.post(
        f"{BASE}/api/auth/login",
        data={"username": username, "password": password},
        headers={"Origin": ORIGIN},
        timeout=10,
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["user"]["username"] == username
    return str(payload.get("csrf_token") or "")


def wait_for_server(proc: subprocess.Popen, timeout: int = 90) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"LAN server exited early with code {proc.returncode}")
        try:
            response = requests.get(f"{BASE}/api/ping", timeout=2)
            if response.status_code == 200:
                return
        except requests.RequestException:
            time.sleep(0.5)
    raise RuntimeError("LAN server did not become ready")


class PlainOccupiedHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:  # noqa: A002
        return

    def do_GET(self) -> None:  # noqa: N802
        body = b"occupied by another service"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    main()
