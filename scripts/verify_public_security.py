from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from io import BytesIO
from pathlib import Path

import requests


ROOT = Path(__file__).resolve().parents[1]
TMP = ROOT / "tmp" / "verify_public_security"
BASE = "http://127.0.0.1:8790"
ADMIN_PASSWORD = "verify-public-password"
ADMIN_TOKEN = "verify-public-api-token-32-characters"
CSRF_HEADER = "X-Yunyu-CSRF"
ORIGIN = BASE


def python_executable_args(*args: str) -> list[str]:
    command = [sys.executable]
    if sys.flags.no_site:
        command.append("-S")
    return [*command, *args]


def main() -> None:
    shutil.rmtree(TMP, ignore_errors=True)
    TMP.mkdir(parents=True, exist_ok=True)
    log_path = ROOT / "tmp" / "verify_public_security_server.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    verify_invalid_public_config()
    verify_existing_admin_password_rotation()
    env = os.environ.copy()
    env.update(
        {
            "YUNYU_PUBLIC_MODE": "1",
            "YUNYU_SESSION_SECRET": "verify-public-session-secret-32-chars-minimum",
            "YUNYU_ADMIN_PASSWORD": ADMIN_PASSWORD,
            "YUNYU_ADMIN_API_TOKEN": ADMIN_TOKEN,
            "YUNYU_TRUSTED_HOSTS": "127.0.0.1,localhost,testserver",
            "YUNYU_SESSION_COOKIE_SECURE": "0",
            "YUNYU_MAX_VOICE_UPLOAD_MB": "1",
            "YUNYU_USERS_PATH": str(TMP / "users.json"),
            "YUNYU_CREDITS_PATH": str(TMP / "credits.json"),
            "YUNYU_REVOKED_SESSIONS_PATH": str(TMP / "revoked_sessions.json"),
            "YUNYU_PROJECTS_PATH": str(TMP / "projects.json"),
            "YUNYU_LIBRARY_ROOT": str(TMP / "library"),
        }
    )
    with log_path.open("w", encoding="utf-8") as log:
        proc = subprocess.Popen(
            python_executable_args(
                "-m",
                "uvicorn",
                "yunyu_shortvideo_factory.app:app",
                "--host",
                "127.0.0.1",
                "--port",
                "8790",
            ),
            cwd=str(ROOT),
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            wait_for_server(proc)
            verify_security()
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=10)
            shutil.rmtree(TMP, ignore_errors=True)
    print("OK")
    print(f"log={log_path}")


def verify_invalid_public_config() -> None:
    base_env = os.environ.copy()
    base_env.update(
        {
            "YUNYU_PUBLIC_MODE": "1",
            "YUNYU_SESSION_SECRET": "verify-public-session-secret-32-chars-minimum",
            "YUNYU_ADMIN_USERNAME": "admin",
            "YUNYU_TRUSTED_HOSTS": "127.0.0.1,localhost,testserver",
            "YUNYU_SESSION_COOKIE_SECURE": "0",
            "YUNYU_USERS_PATH": str(TMP / "invalid_users.json"),
            "YUNYU_CREDITS_PATH": str(TMP / "invalid_credits.json"),
        }
    )
    cases = [
        ({"YUNYU_ADMIN_PASSWORD": "1234567890", "YUNYU_ADMIN_API_TOKEN": ADMIN_TOKEN}, "YUNYU_ADMIN_PASSWORD"),
        ({"YUNYU_ADMIN_PASSWORD": "aaaaaaaaaaaaaa", "YUNYU_ADMIN_API_TOKEN": ADMIN_TOKEN}, "YUNYU_ADMIN_PASSWORD"),
        ({"YUNYU_ADMIN_PASSWORD": "admin2026202600", "YUNYU_ADMIN_API_TOKEN": ADMIN_TOKEN}, "YUNYU_ADMIN_PASSWORD"),
        ({"YUNYU_ADMIN_PASSWORD": ADMIN_PASSWORD, "YUNYU_ADMIN_API_TOKEN": "short-token"}, "YUNYU_ADMIN_API_TOKEN"),
    ]
    for overrides, expected in cases:
        env = base_env.copy()
        env.update(overrides)
        result = subprocess.run(
            python_executable_args("-c", "import yunyu_shortvideo_factory.app"),
            cwd=str(ROOT),
            env=env,
            text=True,
            capture_output=True,
            timeout=30,
        )
        combined = f"{result.stdout}\n{result.stderr}"
        assert result.returncode != 0, combined
        assert expected in combined, combined


def verify_existing_admin_password_rotation() -> None:
    users_path = TMP / "rotated_users.json"
    env = os.environ.copy()
    env.update(
        {
            "YUNYU_ADMIN_USERNAME": "admin",
            "YUNYU_ADMIN_PASSWORD": ADMIN_PASSWORD,
            "YUNYU_USERS_PATH": str(users_path),
        }
    )
    code = r'''
import json
import os
from pathlib import Path
from yunyu_shortvideo_factory.credits import DEFAULT_ACCOUNT_ID
from yunyu_shortvideo_factory.security import bootstrap_auth_store
from yunyu_shortvideo_factory.users import UserStore, _hash_password

path = Path(os.environ["YUNYU_USERS_PATH"])
path.parent.mkdir(parents=True, exist_ok=True)
path.write_text(json.dumps({
    "version": 1,
    "users": {
        "admin": {
            "id": "admin",
            "username": "admin",
            "display_name": "Old Admin",
            "role": "admin",
            "status": "active",
            "credit_account_id": DEFAULT_ACCOUNT_ID,
            "session_version": 0,
            "password_hash": _hash_password("1234567890"),
            "created_at": "",
            "updated_at": "",
            "last_login_at": "",
        }
    },
}, ensure_ascii=False), encoding="utf-8")
bootstrap_auth_store()
store = UserStore()
assert store.authenticate("admin", os.environ["YUNYU_ADMIN_PASSWORD"])
assert not store.authenticate("admin", "1234567890")
rotated = store.get_user("admin")
assert int(rotated["session_version"]) >= 1
assert rotated["role"] == "admin"
assert rotated["status"] == "active"
'''
    result = subprocess.run(
        python_executable_args("-c", code),
        cwd=str(ROOT),
        env=env,
        text=True,
        capture_output=True,
        timeout=30,
    )
    combined = f"{result.stdout}\n{result.stderr}"
    assert result.returncode == 0, combined


def wait_for_server(proc: subprocess.Popen, timeout: int = 90) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"public security server exited early with code {proc.returncode}")
        try:
            response = requests.get(f"{BASE}/api/ping", timeout=2)
            if response.status_code == 200:
                return
        except requests.RequestException:
            time.sleep(0.5)
    raise RuntimeError("public security server did not become ready")


def verify_security() -> None:
    session = requests.Session()

    response = session.get(f"{BASE}/api/settings", timeout=10)
    assert response.status_code == 401, response.text
    assert response.headers.get("X-Content-Type-Options") == "nosniff", response.headers
    assert response.headers.get("Cache-Control") == "no-store", response.headers

    response = session.get(f"{BASE}/", allow_redirects=False, timeout=10)
    assert response.status_code == 200, response.status_code
    assert "云屿短视频工厂" in response.text and "产品能力" in response.text

    response = session.get(f"{BASE}/app", allow_redirects=False, timeout=10)
    assert response.status_code == 303, response.status_code
    assert response.headers["location"].startswith("/login?next=/app"), response.headers.get("location")

    response = session.get(f"{BASE}/login", timeout=10)
    assert response.status_code == 200
    assert "用户名" in response.text
    assert "密码" in response.text

    unknown_user = verify_failed_browser_login(session, "nobody@example.com", "wrong-password")
    wrong_password = verify_failed_browser_login(session, "admin", "wrong-password")
    assert "nobody@example.com" in unknown_user.text
    assert "admin" in wrong_password.text
    assert "用户名不存在或密码错误" in unknown_user.text
    assert "用户名不存在或密码错误" in wrong_password.text
    assert "请联系管理员核实账号是否已开通" in unknown_user.text
    assert "wrong-password" not in unknown_user.text + wrong_password.text

    response = session.post(
        f"{BASE}/api/auth/login",
        data={"username": "admin", "password": "wrong"},
        headers={"Origin": ORIGIN},
        timeout=10,
    )
    assert response.status_code == 401, response.text

    response = session.post(
        f"{BASE}/api/auth/login",
        data={"username": "admin", "password": ADMIN_PASSWORD},
        headers={"Origin": "http://evil.example"},
        timeout=10,
    )
    assert response.status_code == 403, response.text

    response = session.post(
        f"{BASE}/api/auth/login",
        data={"username": "admin", "password": ADMIN_PASSWORD},
        headers={"Origin": ORIGIN},
        timeout=10,
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    csrf = payload["csrf_token"]
    assert csrf
    assert payload["user"]["role"] == "admin"
    assert any(cookie.name == "yunyu_session" for cookie in session.cookies)

    response = session.get(f"{BASE}/api/settings", timeout=10)
    assert response.status_code == 200, response.text
    assert response.headers.get("X-Content-Type-Options") == "nosniff"
    assert response.headers.get("X-Frame-Options") == "DENY"


    assert response.headers.get("Cache-Control") == "no-store", response.headers

    response = session.post(f"{BASE}/api/credits/quote", json={"operation": "mix_preview"}, timeout=10)
    assert response.status_code == 403, response.text

    response = session.post(
        f"{BASE}/api/credits/quote",
        json={"operation": "mix_preview"},
        headers={CSRF_HEADER: csrf},
        timeout=10,
    )
    assert response.status_code == 200, response.text

    response = requests.post(
        f"{BASE}/api/credits/quote",
        json={"operation": "mix_preview"},
        headers={"Authorization": f"Bearer {ADMIN_TOKEN}"},
        timeout=10,
    )
    assert response.status_code == 200, response.text

    response = session.get(f"{BASE}/docs", timeout=10)
    assert response.status_code == 404, response.status_code

    response = session.post(f"{BASE}/api/materials/open", headers={CSRF_HEADER: csrf}, timeout=10)
    assert response.status_code == 403, response.text

    response = session.post(
        f"{BASE}/api/voices",
        data={"name": "verify_public_voice"},
        files={"file": ("voice.wav", BytesIO(b"0" * (2 * 1024 * 1024)), "audio/wav")},
        headers={CSRF_HEADER: csrf},
        timeout=20,
    )
    assert response.status_code == 413, response.text

    response = session.post(f"{BASE}/api/auth/logout", timeout=10)
    assert response.status_code == 403, response.text
    response = session.post(f"{BASE}/api/auth/logout", headers={CSRF_HEADER: csrf}, timeout=10)
    assert response.status_code == 200, response.text

    response = requests.get(f"{BASE}/api/ping", headers={"Host": "evil.example"}, timeout=10)
    assert response.status_code == 400, response.status_code


def verify_failed_browser_login(session: requests.Session, username: str, password: str) -> requests.Response:
    response = session.post(
        f"{BASE}/login",
        data={"username": username, "password": password, "next": "/app"},
        headers={"Origin": ORIGIN},
        allow_redirects=False,
        timeout=10,
    )
    assert response.status_code == 401, response.status_code
    assert response.headers.get("Cache-Control") == "no-store", response.headers
    assert "Set-Cookie" not in response.headers, response.headers
    return response


if __name__ == "__main__":
    main()
