"""Verify Agent progressive disclosure and archived-account write boundaries."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import requests


ROOT = Path(__file__).resolve().parents[1]
TMP = ROOT / "tmp" / "verify_visibility_and_archive_boundaries"
BASE = "http://127.0.0.1:8793"
ADMIN_PASSWORD = "verify-visibility-owner-2026"
EMPLOYEE_ID = "13800000031"
EMPLOYEE_PASSWORD = "verify-visibility-employee-2026"


def wait_for_server(proc: subprocess.Popen) -> None:
    deadline = time.time() + 60
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"visibility verification server exited with {proc.returncode}")
        try:
            if requests.get(f"{BASE}/api/ping", timeout=2).status_code == 200:
                return
        except requests.RequestException:
            time.sleep(0.25)
    raise RuntimeError("visibility verification server did not become ready")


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


def create_ready_account(session: requests.Session) -> str:
    response = session.post(
        f"{BASE}/api/accounts",
        json={"project_id": "yunyu", "name": "visibility boundary account", "platform": "douyin"},
        timeout=10,
    )
    response.raise_for_status()
    account_id = str(response.json()["id"])
    sections = {
        "identity": ("business", "offer"),
        "positioning": ("positioning", "style"),
        "audience": ("audience", "conversion_path"),
        "history": ("history", "baseline"),
        "benchmarks": ("benchmarks", "constraints"),
    }
    for index, (section, fields) in enumerate(sections.items(), start=1):
        response = session.post(
            f"{BASE}/api/accounts/{account_id}/intake",
            json={"payload": {section: {field: f"visibility-{index}-{field}" for field in fields}}},
            timeout=10,
        )
        response.raise_for_status()
    return account_id


def stream_events(session: requests.Session, run_id: str, account_id: str) -> list[dict]:
    events: list[dict] = []
    with session.get(
        f"{BASE}/api/agent/runs/{run_id}/events",
        params={"account_id": account_id},
        stream=True,
        timeout=20,
    ) as response:
        response.raise_for_status()
        for line in response.iter_lines(decode_unicode=True):
            if not line or not line.startswith("data:"):
                continue
            event = json.loads(line.split(":", 1)[1].strip())
            events.append(event)
            if event.get("type") in {"run.completed", "run.failed", "run.cancelled"}:
                break
    return events


def assert_denied(response: requests.Response, label: str) -> None:
    assert response.status_code in {400, 403, 404, 409}, (label, response.status_code, response.text[:300])


def verify() -> None:
    admin = login("admin", ADMIN_PASSWORD)
    employee_response = admin.post(
        f"{BASE}/api/users",
        json={
            "username": EMPLOYEE_ID,
            "phone": EMPLOYEE_ID,
            "password": EMPLOYEE_PASSWORD,
            "display_name": "visibility employee",
        },
        timeout=10,
    )
    employee_response.raise_for_status()
    employee = login(EMPLOYEE_ID, EMPLOYEE_PASSWORD)
    account_id = create_ready_account(employee)

    thread_response = employee.post(
        f"{BASE}/api/agent/threads",
        json={"account_id": account_id, "title": "visibility boundary"},
        timeout=10,
    )
    thread_response.raise_for_status()
    thread_id = str(thread_response.json()["id"])
    run_response = employee.post(
        f"{BASE}/api/agent/runs",
        json={
            "account_id": account_id,
            "thread_id": thread_id,
            "action": "forbidden_check",
            "message": "visibility boundary probe",
        },
        timeout=10,
    )
    run_response.raise_for_status()
    run = run_response.json()
    serialized_run = json.dumps(run, ensure_ascii=False)
    assert "skill_key" not in run, run
    assert "cheat-" not in serialized_run, serialized_run
    events = stream_events(employee, str(run["id"]), account_id)
    assert events and events[-1]["type"] == "run.completed", events
    for event in events:
        payload = event.get("payload") or {}
        assert "skill" not in payload, event
        assert "tool" not in payload, event
        assert "source_ref" not in payload, event
        assert "cheat-" not in json.dumps(payload, ensure_ascii=False), event

    employee_run = employee.get(
        f"{BASE}/api/agent/runs/{run['id']}",
        params={"account_id": account_id},
        timeout=10,
    )
    employee_run.raise_for_status()
    employee_run_payload = employee_run.json()
    assert "action" not in employee_run_payload, employee_run_payload
    assert "error_text" not in employee_run_payload, employee_run_payload
    assert "input_text" not in employee_run_payload, employee_run_payload

    # SSE resume cursors are attacker-controlled headers. Invalid values must
    # fail as a client error, never trigger an integer-conversion server error.
    for endpoint in (
        f"/api/agent/runs/{run['id']}/events",
        f"/api/production/runs/missing/events",
    ):
        response = employee.get(
            f"{BASE}{endpoint}",
            params={"account_id": account_id},
            headers={"Last-Event-ID": "9" * 10_000},
            timeout=10,
        )
        assert response.status_code == 400, (endpoint, response.status_code, response.text[:300])
    response = employee.get(
        f"{BASE}/api/agent/runs/{run['id']}/events",
        params={"account_id": account_id, "after": 10_000_001},
        timeout=10,
    )
    assert response.status_code == 422, (response.status_code, response.text[:300])

    admin_account_id = create_ready_account(admin)
    admin_thread_response = admin.post(
        f"{BASE}/api/agent/threads",
        json={"account_id": admin_account_id, "title": "admin visibility boundary"},
        timeout=10,
    )
    admin_thread_response.raise_for_status()
    admin_run_response = admin.post(
        f"{BASE}/api/agent/runs",
        json={
            "account_id": admin_account_id,
            "thread_id": admin_thread_response.json()["id"],
            "action": "forbidden_check",
            "message": "admin visibility boundary probe",
        },
        timeout=10,
    )
    admin_run_response.raise_for_status()
    admin_run = admin_run_response.json()
    admin_events = stream_events(admin, str(admin_run["id"]), admin_account_id)
    admin_serialized = json.dumps(admin_events, ensure_ascii=False)
    assert "select_skill" in admin_serialized and '"skill"' in admin_serialized and '"source_ref"' in admin_serialized, admin_events

    archived = employee.post(
        f"{BASE}/api/accounts/{account_id}/archive",
        json={"archived": True},
        timeout=10,
    )
    archived.raise_for_status()

    for label, response in (
        (
            "archived account history list",
            employee.get(
                f"{BASE}/api/agent/threads",
                params={"account_id": account_id, "include_archived": "true"},
                timeout=10,
            ),
        ),
        (
            "archived thread detail",
            employee.get(
                f"{BASE}/api/agent/threads/{thread_id}",
                params={"account_id": account_id},
                timeout=10,
            ),
        ),
        (
            "archived run detail",
            employee.get(
                f"{BASE}/api/agent/runs/{run['id']}",
                params={"account_id": account_id},
                timeout=10,
            ),
        ),
        (
            "archived run events",
            employee.get(
                f"{BASE}/api/agent/runs/{run['id']}/events",
                params={"account_id": account_id, "after": 999999},
                timeout=10,
            ),
        ),
        (
            "archived artifacts",
            employee.get(
                f"{BASE}/api/agent/artifacts",
                params={"account_id": account_id},
                timeout=10,
            ),
        ),
    ):
        response.raise_for_status()

    for label, response in (
        (
            "archived new thread",
            employee.post(f"{BASE}/api/agent/threads", json={"account_id": account_id, "title": "blocked"}, timeout=10),
        ),
        (
            "archived thread update",
            employee.post(f"{BASE}/api/agent/threads/{thread_id}", json={"account_id": account_id, "title": "blocked"}, timeout=10),
        ),
        (
            "archived draft save",
            employee.patch(f"{BASE}/api/workflow/draft", json={"account_id": account_id, "draft": {"active_step": 2}}, timeout=10),
        ),
        (
            "archived Agent run",
            employee.post(
                f"{BASE}/api/agent/runs",
                json={"account_id": account_id, "thread_id": thread_id, "action": "forbidden_check", "message": "blocked"},
                timeout=10,
            ),
        ),
        (
            "archived production run",
            employee.post(
                f"{BASE}/api/production/runs",
                json={"account_id": account_id, "kind": "audio", "script": "blocked"},
                timeout=10,
            ),
        ),
    ):
        assert_denied(response, label)

    employee.post(
        f"{BASE}/api/accounts/{account_id}/archive",
        json={"archived": False},
        timeout=10,
    ).raise_for_status()
    print("visibility and archived-account boundary verification passed")


def main() -> None:
    shutil.rmtree(TMP, ignore_errors=True)
    TMP.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.update(
        {
            "YUNYU_PUBLIC_MODE": "1",
            "YUNYU_SESSION_SECRET": "verify-visibility-session-secret-32-chars",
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
            verify()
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
