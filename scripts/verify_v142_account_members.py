from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import requests


ROOT = Path(__file__).resolve().parents[1]
TMP = ROOT / "tmp" / "verify_v142_account_members"
BASE = "http://127.0.0.1:8792"
ADMIN_PASSWORD = "verify-owner-pass-2026"
EMPLOYEE_PASSWORD = "verify-employee-password-2026"
CSRF_HEADER = "X-Yunyu-CSRF"


def wait_for_server(proc: subprocess.Popen, timeout: int = 60) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"member verification server exited with {proc.returncode}")
        try:
            if requests.get(f"{BASE}/api/ping", timeout=2).status_code == 200:
                return
        except requests.RequestException:
            time.sleep(0.25)
    raise RuntimeError("member verification server did not become ready")


def login(username: str, password: str) -> requests.Session:
    session = requests.Session()
    response = session.post(
        f"{BASE}/api/auth/login",
        data={"username": username, "password": password},
        headers={"Origin": BASE},
        timeout=10,
    )
    response.raise_for_status()
    session.headers[CSRF_HEADER] = response.json()["csrf_token"]
    return session


def main() -> None:
    shutil.rmtree(TMP, ignore_errors=True)
    TMP.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.update(
        {
            "YUNYU_PUBLIC_MODE": "1",
            "YUNYU_SESSION_SECRET": "verify-v142-session-secret-32-chars",
            "YUNYU_ADMIN_USERNAME": "admin",
            "YUNYU_ADMIN_PASSWORD": ADMIN_PASSWORD,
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
            [sys.executable, "-m", "uvicorn", "yunyu_shortvideo_factory.app:app", "--host", "127.0.0.1", "--port", "8792"],
            cwd=str(ROOT),
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            wait_for_server(proc)
            verify_membership_flow()
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=10)
    shutil.rmtree(TMP, ignore_errors=True)
    print("v1.4.2 account member verification passed")


def verify_membership_flow() -> None:
    admin = login("admin", ADMIN_PASSWORD)
    created_user = admin.post(
        f"{BASE}/api/users",
        json={"username": "13800000001", "phone": "13800000001", "password": EMPLOYEE_PASSWORD, "display_name": "运营员工"},
        timeout=10,
    )
    created_user.raise_for_status()
    employee = login("13800000001", EMPLOYEE_PASSWORD)

    account = admin.post(
        f"{BASE}/api/accounts",
        json={"project_id": "yunyu", "name": "成员授权回归账号", "platform": "douyin", "visibility": "private"},
        timeout=10,
    )
    account.raise_for_status()
    account_id = account.json()["id"]

    assert employee.get(f"{BASE}/api/accounts/{account_id}/members", timeout=10).status_code == 403
    assert employee.post(f"{BASE}/api/accounts/{account_id}/members", json={"user_id": "admin"}, timeout=10).status_code == 403

    before = employee.get(f"{BASE}/api/accounts", timeout=10)
    before.raise_for_status()
    assert account_id not in {item["id"] for item in before.json()["items"]}, before.text

    members = admin.get(f"{BASE}/api/accounts/{account_id}/members", timeout=10)
    members.raise_for_status()
    assert [item["role"] for item in members.json()["items"]] == ["owner"], members.text

    added = admin.post(
        f"{BASE}/api/accounts/{account_id}/members",
        json={"user_id": "13800000001", "role": "viewer"},
        timeout=10,
    )
    added.raise_for_status()
    assert added.json()["member"]["user"]["username"] == "13800000001", added.text

    # A read-only account member must not be able to mutate account scope data
    # merely because the account ID is known.
    denied_write = employee.patch(
        f"{BASE}/api/accounts/{account_id}",
        json={"name": "viewer must not rename"},
        timeout=10,
    )
    assert denied_write.status_code == 403, denied_write.text
    denied_intake = employee.post(
        f"{BASE}/api/accounts/{account_id}/intake",
        json={"identity": {"business": "viewer", "offer": "viewer"}},
        timeout=10,
    )
    assert denied_intake.status_code == 403, denied_intake.text

    promoted = admin.post(
        f"{BASE}/api/accounts/{account_id}/members",
        json={"user_id": "13800000001", "role": "operator"},
        timeout=10,
    )
    promoted.raise_for_status()
    assert promoted.json()["member"]["role"] == "operator", promoted.text

    after_add = employee.get(f"{BASE}/api/accounts", timeout=10)
    after_add.raise_for_status()
    assert account_id in {item["id"] for item in after_add.json()["items"]}, after_add.text

    archived = admin.post(f"{BASE}/api/accounts/{account_id}/archive", json={"archived": True}, timeout=10)
    archived.raise_for_status()
    assert archived.json()["status"] == "archived", archived.text
    hidden_for_admin = admin.get(f"{BASE}/api/accounts", timeout=10)
    hidden_for_admin.raise_for_status()
    assert account_id not in {item["id"] for item in hidden_for_admin.json()["items"]}, hidden_for_admin.text
    hidden_for_employee = employee.get(f"{BASE}/api/accounts", timeout=10)
    hidden_for_employee.raise_for_status()
    assert account_id not in {item["id"] for item in hidden_for_employee.json()["items"]}, hidden_for_employee.text
    archived_list = admin.get(f"{BASE}/api/accounts?include_archived=true", timeout=10)
    archived_list.raise_for_status()
    assert any(item["id"] == account_id and item["status"] == "archived" for item in archived_list.json()["items"]), archived_list.text
    restored = admin.post(f"{BASE}/api/accounts/{account_id}/archive", json={"archived": False}, timeout=10)
    restored.raise_for_status()
    assert restored.json()["status"] == "onboarding", restored.text

    owner_removal = admin.delete(f"{BASE}/api/accounts/{account_id}/members/admin", timeout=10)
    assert owner_removal.status_code == 400, owner_removal.text

    removed = admin.delete(f"{BASE}/api/accounts/{account_id}/members/13800000001", timeout=10)
    removed.raise_for_status()
    after_remove = employee.get(f"{BASE}/api/accounts", timeout=10)
    after_remove.raise_for_status()
    assert account_id not in {item["id"] for item in after_remove.json()["items"]}, after_remove.text
    denied = employee.get(f"{BASE}/api/accounts/{account_id}/context", timeout=10)
    assert denied.status_code in {400, 403, 404}, denied.text


if __name__ == "__main__":
    main()
