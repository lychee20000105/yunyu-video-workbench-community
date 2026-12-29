"""Exercise request-size checks before FastAPI parses attacker-controlled bodies."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from fastapi.testclient import TestClient


ROOT = Path(__file__).resolve().parents[1]
TMP = ROOT / "tmp" / "verify_request_body_limits"
CSRF_HEADER = "X-Yunyu-CSRF"


def main() -> None:
    shutil.rmtree(TMP, ignore_errors=True)
    TMP.mkdir(parents=True, exist_ok=True)
    os.environ.update(
        {
            "YUNYU_PUBLIC_MODE": "1",
            "YUNYU_SESSION_SECRET": "verify-request-body-limit-session-secret-32-chars",
            "YUNYU_ADMIN_PASSWORD": "body-limit-check-2026!",
            "YUNYU_ADMIN_USERNAME": "admin",
            "YUNYU_TRUSTED_HOSTS": "testserver,127.0.0.1,localhost",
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
    try:
        from yunyu_shortvideo_factory.app import app

        client = TestClient(app)
        login = client.post(
            "/api/auth/login",
            data={"username": "admin", "password": os.environ["YUNYU_ADMIN_PASSWORD"]},
            headers={"Origin": "http://testserver"},
        )
        assert login.status_code == 200, login.text
        csrf = login.json()["csrf_token"]

        oversized_json = client.post(
            "/api/preferences",
            content=b"{}",
            headers={CSRF_HEADER: csrf, "Content-Type": "application/json", "Content-Length": str(1024 * 1024 + 1)},
        )
        assert oversized_json.status_code == 413, oversized_json.text
        assert client.get("/api/preferences").json()["preferences"] == {}

        chunked = client.post(
            "/api/preferences",
            content=b"{}",
            headers={CSRF_HEADER: csrf, "Content-Type": "application/json", "Transfer-Encoding": "chunked"},
        )
        assert chunked.status_code == 411, chunked.text

        oversized_import = client.post(
            "/api/content/import/analyze",
            content=b"x",
            headers={CSRF_HEADER: csrf, "Content-Length": str(26 * 1024 * 1024 + 1)},
        )
        assert oversized_import.status_code == 413, oversized_import.text

        oversized_login = TestClient(app).post(
            "/api/auth/login",
            content=b"x",
            headers={"Origin": "http://testserver", "Content-Length": str(64 * 1024 + 1)},
        )
        assert oversized_login.status_code == 413, oversized_login.text
        print("request body limits verified")
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
