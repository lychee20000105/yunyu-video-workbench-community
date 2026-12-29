from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import requests


ROOT = Path(__file__).resolve().parents[1]
TMP = ROOT / "tmp" / "verify_v143_account_gates"
BASE = "http://127.0.0.1:8793"
PASSWORD = "V143-operator-pass-2026!"


def wait_for_server(proc: subprocess.Popen, timeout: int = 60) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"account gate verification server exited with {proc.returncode}")
        try:
            if requests.get(f"{BASE}/api/ping", timeout=2).status_code == 200:
                return
        except requests.RequestException:
            time.sleep(0.25)
    raise RuntimeError("account gate verification server did not become ready")


def login() -> requests.Session:
    session = requests.Session()
    response = session.post(
        f"{BASE}/api/auth/login",
        data={"username": "admin", "password": PASSWORD},
        headers={"Origin": BASE},
        timeout=10,
    )
    response.raise_for_status()
    session.headers["X-Yunyu-CSRF"] = response.json()["csrf_token"]
    return session


def assert_blocked(session: requests.Session, account_id: str = "") -> None:
    suffix = {"account_id": account_id} if account_id else {}
    requests_to_check = [
        lambda: session.post(f"{BASE}/api/script", data={"topic": "测试选题", **suffix}, timeout=10),
        lambda: session.post(f"{BASE}/api/copy-agent", json={"action": "keyword_script", "content": "测试内容", **suffix}, timeout=10),
        lambda: session.post(f"{BASE}/api/audio", data={"script": "测试文案", **suffix}, timeout=10),
        lambda: session.post(f"{BASE}/api/audio/mix-preview", data={"audio_filename": "missing.wav", **suffix}, timeout=10),
        lambda: session.post(f"{BASE}/api/generate", data={"script": "测试文案", **suffix}, timeout=10),
        lambda: session.post(f"{BASE}/api/batch/generate", json={"scripts": ["测试文案"], "account_id": account_id, "operating_account_id": account_id}, timeout=10),
        lambda: session.get(f"{BASE}/api/download/missing.mp4", params=suffix, timeout=10),
    ]
    for request in requests_to_check:
        response = request()
        assert response.status_code == 409, (response.request.method, response.request.url, response.status_code, response.text)


def main() -> None:
    shutil.rmtree(TMP, ignore_errors=True)
    TMP.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.update(
        {
            "YUNYU_PUBLIC_MODE": "1",
            "YUNYU_SESSION_SECRET": "verify-v143-session-secret-32-chars",
            "YUNYU_ADMIN_USERNAME": "admin",
            "YUNYU_ADMIN_PASSWORD": PASSWORD,
            "YUNYU_TRUSTED_HOSTS": "127.0.0.1,localhost",
            "YUNYU_SESSION_COOKIE_SECURE": "0",
            "YUNYU_USERS_PATH": str(TMP / "users.json"),
            "YUNYU_CREDITS_PATH": str(TMP / "credits.json"),
            "YUNYU_REVOKED_SESSIONS_PATH": str(TMP / "revoked_sessions.json"),
            "YUNYU_PROJECTS_PATH": str(TMP / "projects.json"),
            "YUNYU_AGENT_DB_PATH": str(TMP / "agent.db"),
            "YUNYU_LIBRARY_ROOT": str(TMP / "library"),
        }
    )
    log_path = TMP / "server.log"
    with log_path.open("w", encoding="utf-8") as log:
        proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "yunyu_shortvideo_factory.app:app", "--host", "127.0.0.1", "--port", "8793"],
            cwd=str(ROOT),
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            wait_for_server(proc)
            session = login()
            assert_blocked(session)
            account = session.post(
                f"{BASE}/api/accounts",
                json={"project_id": "yunyu", "name": "未完成前采回归账号", "platform": "douyin"},
                timeout=10,
            )
            account.raise_for_status()
            account_id = str(account.json()["id"])
            assert_blocked(session, account_id)
            assert session.get(f"{BASE}/api/categories", timeout=10).status_code == 200
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=10)
    shutil.rmtree(TMP, ignore_errors=True)
    print("v1.4.3 account gate verification passed")


if __name__ == "__main__":
    main()
