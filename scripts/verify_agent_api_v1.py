from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import requests


ROOT = Path(__file__).resolve().parents[1]
TMP = ROOT / "tmp" / "verify_agent_api_v1"
DEFAULT_BASE = "http://127.0.0.1:8794"
ADMIN_PASSWORD = "verify-agent-api-password-2026"


def wait_for_server(proc: subprocess.Popen, base: str, timeout: int = 60) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"agent API verification server exited with {proc.returncode}")
        try:
            if requests.get(f"{base}/api/ping", timeout=2).status_code == 200:
                return
        except requests.RequestException:
            time.sleep(0.25)
    raise RuntimeError("agent API verification server did not become ready")


def login(base: str) -> requests.Session:
    session = requests.Session()
    response = session.post(
        f"{base}/api/auth/login",
        data={"username": "admin", "password": ADMIN_PASSWORD},
        headers={"Origin": base},
        timeout=10,
    )
    response.raise_for_status()
    session.headers["X-Yunyu-CSRF"] = response.json()["csrf_token"]
    return session


def verify(base: str) -> None:
    http = login(base)
    capabilities = http.get(f"{base}/api/agent/capabilities", timeout=10)
    capabilities.raise_for_status()
    assert capabilities.json()["details_collapsed_by_default"] is True

    account_response = http.post(
        f"{base}/api/accounts",
        json={"project_id": "api-regression", "name": "API 回归账号", "platform": "douyin"},
        timeout=10,
    )
    account_response.raise_for_status()
    account = account_response.json()
    account_id = str(account["id"])
    blocked_content = http.post(
        f"{base}/api/content/items",
        json={"account_id": account_id, "platform": "douyin", "title": "pre-intake content must be blocked"},
        timeout=10,
    )
    assert blocked_content.status_code == 409, blocked_content.text
    blocked_analysis = http.post(
        f"{base}/api/content/import/analyze",
        data={"account_id": account_id},
        files={"file": ("blocked.csv", b"title,plays\nsample,1\n", "text/csv")},
        timeout=10,
    )
    assert blocked_analysis.status_code == 409, blocked_analysis.text
    intake_fields = {
        "identity": ("business", "offer"),
        "positioning": ("positioning", "style"),
        "audience": ("audience", "conversion_path"),
        "history": ("history", "baseline"),
        "benchmarks": ("benchmarks", "constraints"),
    }
    for index, (section, fields) in enumerate(intake_fields.items(), start=1):
        response = http.post(
            f"{base}/api/accounts/{account_id}/intake",
            json={"payload": {section: {field: f"API 回归-{index}-{field}" for field in fields}}},
            timeout=10,
        )
        response.raise_for_status()
        account = response.json()
    assert account["intake"]["status"] == "completed"

    oversized = http.post(
        f"{base}/api/content/import/analyze",
        data={"account_id": account_id},
        files={"file": ("oversized.csv", b"0" * (25 * 1024 * 1024 + 1), "text/csv")},
        timeout=30,
    )
    assert oversized.status_code == 413, oversized.text

    thread_response = http.post(
        f"{base}/api/agent/threads",
        json={"title": "API 回归", "account_id": account_id},
        timeout=10,
    )
    thread_response.raise_for_status()
    thread = thread_response.json()
    run_response = http.post(
        f"{base}/api/agent/runs",
        json={
            "thread_id": thread["id"],
            "account_id": account_id,
            "action": "forbidden_check",
            "message": "这是最好的、百分百有效的方案。",
        },
        timeout=10,
    )
    run_response.raise_for_status()
    run = run_response.json()
    assert run["status"] == "queued"

    event_types: list[str] = []
    first_event_at = 0.0
    with http.get(
        f"{base}/api/agent/runs/{run['id']}/events",
        params={"account_id": account_id},
        stream=True,
        timeout=20,
    ) as response:
        response.raise_for_status()
        for line in response.iter_lines(decode_unicode=True):
            if not line or not line.startswith("event:"):
                continue
            event_type = line.split(":", 1)[1].strip()
            event_types.append(event_type)
            if event_type == "message.delta" and not first_event_at:
                first_event_at = time.monotonic()
            if event_type in {"run.completed", "run.failed", "run.cancelled"}:
                break
    assert event_types and event_types[0] == "run.started"
    assert "message.delta" in event_types
    assert event_types[-1] == "run.completed"
    assert first_event_at > 0

    saved = http.get(f"{base}/api/agent/threads/{thread['id']}", params={"account_id": account_id}, timeout=10)
    saved.raise_for_status()
    saved_payload = saved.json()
    assert len(saved_payload["messages"]) == 2 and len(saved_payload["artifacts"]) == 1

    content_response = http.post(
        f"{base}/api/content/items",
        json={"account_id": account_id, "platform": "douyin", "title": "API 验证内容", "body": "只使用固定样本。"},
        timeout=10,
    )
    content_response.raise_for_status()
    content = content_response.json()
    first = http.post(
        f"{base}/api/content/items/{content['id']}/predictions",
        json={"account_id": account_id, "scores": {"hook": 6}, "prediction_text": "中等"},
        timeout=10,
    )
    first.raise_for_status()
    second = http.post(
        f"{base}/api/content/items/{content['id']}/predictions",
        json={"account_id": account_id, "scores": {"hook": 7}, "prediction_text": "新版本"},
        timeout=10,
    )
    second.raise_for_status()
    assert first.json()["id"] != second.json()["id"]
    predictions = http.get(
        f"{base}/api/content/predictions",
        params={"content_id": content["id"], "account_id": account_id},
        timeout=10,
    )
    predictions.raise_for_status()
    assert len(predictions.json()["items"]) == 2

    metrics_response = http.post(
        f"{base}/api/content/items/{content['id']}/metrics",
        json={"account_id": account_id, "metrics": {"views": 1000, "orders": 2}},
        timeout=10,
    )
    metrics_response.raise_for_status()
    metrics = http.get(
        f"{base}/api/content/metrics",
        params={"content_id": content["id"], "account_id": account_id},
        timeout=10,
    )
    metrics.raise_for_status()
    assert metrics.json()["items"][0]["metrics"]["orders"] == 2

    retrospective_response = http.post(
        f"{base}/api/content/items/{content['id']}/retrospectives",
        json={"account_id": account_id, "result_text": "固定样本复盘", "learnings": ["继续验证"]},
        timeout=10,
    )
    retrospective_response.raise_for_status()
    retrospectives = http.get(
        f"{base}/api/content/retrospectives",
        params={"content_id": content["id"], "account_id": account_id},
        timeout=10,
    )
    retrospectives.raise_for_status()
    assert retrospectives.json()["items"][0]["learnings"] == ["继续验证"]

    observation_response = http.post(
        f"{base}/api/accounts/{account_id}/observations",
        json={"statement": "开头细节需要继续验证", "direction": "unknown", "source_content_id": content["id"]},
        timeout=10,
    )
    observation_response.raise_for_status()
    observation = observation_response.json()
    assert observation["status"] == "open"
    updated_observation = http.patch(
        f"{base}/api/accounts/{account_id}/observations/{observation['id']}",
        json={"status": "refuted", "direction": "lower"},
        timeout=10,
    )
    updated_observation.raise_for_status()
    assert updated_observation.json()["status"] == "refuted"
    assert updated_observation.json()["direction"] == "lower"

    skills = http.get(f"{base}/api/agent/skills", timeout=10)
    skills.raise_for_status()
    assert any(item["key"] == "cheat-score-blind" for item in skills.json()["items"])
    print(json.dumps({"agent_api": "passed", "events": event_types, "skills": len(skills.json()["items"])}, ensure_ascii=False))


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Agent API regression in an isolated local service.")
    parser.add_argument("--base", help="Explicitly test an already-running service; never used implicitly.")
    args = parser.parse_args()
    if args.base:
        verify(args.base.rstrip("/"))
        return

    shutil.rmtree(TMP, ignore_errors=True)
    TMP.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.update(
        {
            "YUNYU_PUBLIC_MODE": "1",
            "YUNYU_SESSION_SECRET": "verify-agent-api-session-secret-32-chars",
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
    base = DEFAULT_BASE
    log_path = TMP / "server.log"
    with log_path.open("w", encoding="utf-8") as log:
        proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "yunyu_shortvideo_factory.app:app", "--host", "127.0.0.1", "--port", "8794"],
            cwd=str(ROOT),
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            wait_for_server(proc, base)
            verify(base)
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
