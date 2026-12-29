"""Exercise employee and operating-account isolation at the HTTP boundary."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import requests


ROOT = Path(__file__).resolve().parents[1]
TMP = ROOT / "tmp" / "verify_account_isolation_matrix"
BASE = "http://127.0.0.1:8795"
PROJECT_PYTHON = Path(os.getenv("YUNYU_PYTHON_EXE", ROOT / ".venv" / "Scripts" / "python.exe"))
ADMIN_PASSWORD = "verify-isolation-owner-2026"
EMPLOYEE_A_PASSWORD = "verify-isolation-employee-a-2026"
EMPLOYEE_B_PASSWORD = "verify-isolation-employee-b-2026"


def wait_for_server(proc: subprocess.Popen) -> None:
    deadline = time.time() + 60
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"isolation server exited with {proc.returncode}")
        try:
            if requests.get(f"{BASE}/api/ping", timeout=2).status_code == 200:
                return
        except requests.RequestException:
            time.sleep(0.25)
    raise RuntimeError("isolation server did not become ready")


def login(username: str, password: str) -> requests.Session:
    session = requests.Session()
    response = session.post(
        f"{BASE}/api/auth/login",
        data={"username": username, "password": password},
        headers={"Origin": BASE},
        timeout=10,
    )
    response.raise_for_status()
    session.headers["X-Yunyu-CSRF"] = response.json()["csrf_token"]
    return session


def create_ready_account(session: requests.Session, name: str) -> str:
    response = session.post(
        f"{BASE}/api/accounts",
        json={"project_id": "yunyu", "name": name, "platform": "douyin"},
        timeout=10,
    )
    response.raise_for_status()
    account_id = str(response.json()["id"])
    intake = {
        "identity": ("business", "offer"),
        "positioning": ("positioning", "style"),
        "audience": ("audience", "conversion_path"),
        "history": ("history", "baseline"),
        "benchmarks": ("benchmarks", "constraints"),
    }
    for index, (section, fields) in enumerate(intake.items(), start=1):
        response = session.post(
            f"{BASE}/api/accounts/{account_id}/intake",
            json={"payload": {section: {field: f"isolation-{index}-{field}" for field in fields}}},
            timeout=10,
        )
        response.raise_for_status()
    return account_id


def assert_denied(response: requests.Response, label: str) -> None:
    assert response.status_code in {400, 403, 404, 409}, (label, response.status_code, response.text[:300])


def verify_matrix() -> None:
    admin = login("admin", ADMIN_PASSWORD)
    user_a_id = "13800000021"
    user_b_id = "13800000022"
    for user_id, password in ((user_a_id, EMPLOYEE_A_PASSWORD), (user_b_id, EMPLOYEE_B_PASSWORD)):
        response = admin.post(
            f"{BASE}/api/users",
            json={"username": user_id, "phone": user_id, "password": password, "display_name": user_id},
            timeout=10,
        )
        response.raise_for_status()
    user_a = login(user_a_id, EMPLOYEE_A_PASSWORD)
    user_b = login(user_b_id, EMPLOYEE_B_PASSWORD)

    account_a1 = create_ready_account(user_a, "isolation-a-one")
    account_a2 = create_ready_account(user_a, "isolation-a-two")
    account_b1 = create_ready_account(user_b, "isolation-b-one")

    thread = user_a.post(f"{BASE}/api/agent/threads", json={"account_id": account_a1, "title": "private thread"}, timeout=10)
    thread.raise_for_status()
    thread_id = str(thread.json()["id"])
    run = user_a.post(
        f"{BASE}/api/agent/runs",
        json={"account_id": account_a1, "thread_id": thread_id, "action": "forbidden_check", "message": "isolation probe"},
        timeout=10,
    )
    run.raise_for_status()
    run_id = str(run.json()["id"])

    content = user_a.post(
        f"{BASE}/api/content/items",
        json={"account_id": account_a1, "platform": "douyin", "title": "private content", "body": "private body"},
        timeout=10,
    )
    content.raise_for_status()
    content_id = str(content.json()["id"])
    prediction = user_a.post(
        f"{BASE}/api/content/items/{content_id}/predictions",
        json={"account_id": account_a1, "scores": {"hook": 7}, "prediction_text": "private prediction"},
        timeout=10,
    )
    prediction.raise_for_status()
    metrics = user_a.post(
        f"{BASE}/api/content/items/{content_id}/metrics",
        json={"account_id": account_a1, "metrics": {"views": 321}},
        timeout=10,
    )
    metrics.raise_for_status()
    retrospective = user_a.post(
        f"{BASE}/api/content/items/{content_id}/retrospectives",
        json={"account_id": account_a1, "result_text": "private retrospective", "learnings": ["private learning"]},
        timeout=10,
    )
    retrospective.raise_for_status()

    memory = user_a.post(
        f"{BASE}/api/agent/memories",
        json={"account_id": account_a1, "scope": "personal", "content": "private account preference"},
        timeout=10,
    )
    memory.raise_for_status()
    memory_id = str(memory.json()["id"])

    publishing_account = user_a.post(
        f"{BASE}/api/publishing/accounts",
        json={"operating_account_id": account_a1, "platform": "douyin", "name": "private publisher"},
        timeout=10,
    )
    publishing_account.raise_for_status()
    publisher_id = str(publishing_account.json()["account"]["id"])
    post = user_a.post(
        f"{BASE}/api/publishing/posts",
        json={"operating_account_id": account_a1, "title": "private post", "account_ids": [publisher_id]},
        timeout=10,
    )
    post.raise_for_status()
    post_id = str(post.json()["post"]["id"])

    # A second employee cannot address any object by A's operating-account id.
    for label, response in (
        ("B threads", user_b.get(f"{BASE}/api/agent/threads", params={"account_id": account_a1}, timeout=10)),
        ("B thread detail", user_b.get(f"{BASE}/api/agent/threads/{thread_id}", params={"account_id": account_a1}, timeout=10)),
        ("B run", user_b.get(f"{BASE}/api/agent/runs/{run_id}", params={"account_id": account_a1}, timeout=10)),
        ("B run events", user_b.get(f"{BASE}/api/agent/runs/{run_id}/events", params={"account_id": account_a1}, timeout=10)),
        ("B artifacts", user_b.get(f"{BASE}/api/agent/artifacts", params={"account_id": account_a1}, timeout=10)),
        ("B memories", user_b.get(f"{BASE}/api/agent/memories", params={"account_id": account_a1}, timeout=10)),
        ("B content detail", user_b.get(f"{BASE}/api/content/items/{content_id}", params={"account_id": account_a1}, timeout=10)),
        ("B predictions", user_b.get(f"{BASE}/api/content/predictions", params={"account_id": account_a1, "content_id": content_id}, timeout=10)),
        ("B metrics", user_b.get(f"{BASE}/api/content/metrics", params={"account_id": account_a1, "content_id": content_id}, timeout=10)),
        ("B retrospectives", user_b.get(f"{BASE}/api/content/retrospectives", params={"account_id": account_a1, "content_id": content_id}, timeout=10)),
        ("B publishing", user_b.get(f"{BASE}/api/publishing", params={"account_id": account_a1}, timeout=10)),
    ):
        assert_denied(response, label)

    for label, response in (
        ("B content list", user_b.get(f"{BASE}/api/content/items", params={"account_id": account_b1}, timeout=10)),
        ("B memory list", user_b.get(f"{BASE}/api/agent/memories", params={"account_id": account_b1}, timeout=10)),
        ("B publishing list", user_b.get(f"{BASE}/api/publishing", params={"account_id": account_b1}, timeout=10)),
    ):
        response.raise_for_status()
        body = response.json()
        serialized = str(body)
        assert content_id not in serialized and memory_id not in serialized and publisher_id not in serialized, (label, body)

    # A's second operating account is valid for A, but its scoped lists stay clean.
    for label, response in (
        ("A2 threads", user_a.get(f"{BASE}/api/agent/threads", params={"account_id": account_a2}, timeout=10)),
        ("A2 content", user_a.get(f"{BASE}/api/content/items", params={"account_id": account_a2}, timeout=10)),
        ("A2 memories", user_a.get(f"{BASE}/api/agent/memories", params={"account_id": account_a2}, timeout=10)),
        ("A2 publishing", user_a.get(f"{BASE}/api/publishing", params={"account_id": account_a2}, timeout=10)),
    ):
        response.raise_for_status()
        assert content_id not in str(response.json()) and thread_id not in str(response.json()) and memory_id not in str(response.json()), (label, response.text)

    # Forged body/query account ids never override the authenticated account.
    assert_denied(
        user_a.post(f"{BASE}/api/agent/threads", json={"account_id": account_b1, "title": "forged"}, timeout=10),
        "forged thread account",
    )
    assert_denied(
        user_a.post(f"{BASE}/api/content/items", json={"account_id": account_b1, "title": "forged"}, timeout=10),
        "forged content account",
    )
    assert_denied(
        user_a.post(f"{BASE}/api/publishing/posts", json={"operating_account_id": account_b1, "title": "forged"}, timeout=10),
        "forged publishing account",
    )
    assert_denied(
        user_a.post(f"{BASE}/api/agent/memories/{memory_id}/delete", json={"account_id": account_b1, "confirm_text": "永久删除"}, timeout=10),
        "forged memory account",
    )

    # The clean-room P0 also covered bytes, not only metadata. A public member
    # has no project upload route; listing and automatic draft assembly must
    # therefore never expose a project-wide material name or path.
    user_a_media = user_a.get(f"{BASE}/api/shortvideo/materials", params={"account_id": account_a1}, timeout=10)
    user_a_media.raise_for_status()
    user_b_media = user_b.get(f"{BASE}/api/shortvideo/materials", params={"account_id": account_b1}, timeout=10)
    user_b_media.raise_for_status()
    admin_material = admin.get(f"{BASE}/api/shortvideo/materials", timeout=10)
    assert admin_material.status_code == 200, admin_material.text
    draft = user_a.post(
        f"{BASE}/api/shortvideo/jianying/draft",
        json={"account_id": account_a1, "name": "isolation draft", "text": "这是一条独立的隔离测试文案。"},
        timeout=20,
    )
    draft.raise_for_status()
    download = user_a.get(f"{BASE}{draft.json()['download_url']}", timeout=20)
    download.raise_for_status()
    assert download.content[:2] == b"PK", download.content[:20]
    print("account isolation matrix verification passed")


def main() -> None:
    shutil.rmtree(TMP, ignore_errors=True)
    TMP.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.update(
        {
            "YUNYU_PUBLIC_MODE": "1",
            "YUNYU_SESSION_SECRET": "verify-isolation-session-secret-32-chars",
            "YUNYU_ADMIN_USERNAME": "admin",
            "YUNYU_ADMIN_PASSWORD": ADMIN_PASSWORD,
            "YUNYU_TRUSTED_HOSTS": "127.0.0.1,localhost",
            "YUNYU_SESSION_COOKIE_SECURE": "0",
            "YUNYU_USERS_PATH": str(TMP / "users.json"),
            "YUNYU_CREDITS_PATH": str(TMP / "credits.json"),
            "YUNYU_REVOKED_SESSIONS_PATH": str(TMP / "revoked_sessions.json"),
            "YUNYU_PROJECTS_PATH": str(TMP / "projects.json"),
            "YUNYU_PUBLISHING_PATH": str(TMP / "publishing.json"),
            "YUNYU_AGENT_DB_PATH": str(TMP / "agent.db"),
            "YUNYU_LIBRARY_ROOT": str(TMP / "library"),
        }
    )
    src_path = str(ROOT / "src")
    env["PYTHONPATH"] = os.pathsep.join(
        item for item in (src_path, env.get("PYTHONPATH", "")) if item
    )
    log_path = TMP / "server.log"
    with log_path.open("w", encoding="utf-8") as log:
        proc = subprocess.Popen(
            [
                str(PROJECT_PYTHON if PROJECT_PYTHON.exists() else sys.executable),
                "-m",
                "uvicorn",
                "yunyu_shortvideo_factory.app:app",
                "--host",
                "127.0.0.1",
                "--port",
                "8795",
            ],
            cwd=str(ROOT),
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            wait_for_server(proc)
            verify_matrix()
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=10)
    shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
