"""Exercise cross-user mutable state that ordinary regression flows can miss."""

from __future__ import annotations

import os
import tempfile
import json
from pathlib import Path

from fastapi.testclient import TestClient


def _login(app, username: str, password: str) -> TestClient:
    client = TestClient(app, raise_server_exceptions=False)
    response = client.post(
        "/api/auth/login",
        data={"username": username, "password": password},
        headers={"Origin": "http://testserver"},
    )
    assert response.status_code == 200, response.text
    client.headers["X-Yunyu-CSRF"] = response.json()["csrf_token"]
    return client


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="yunyu-adversarial-") as raw_root:
        root = Path(raw_root)
        os.environ.update(
            {
                "YUNYU_PUBLIC_MODE": "1",
                "YUNYU_SESSION_SECRET": "adversarial-boundary-session-secret-32",
                "YUNYU_ADMIN_USERNAME": "admin",
                "YUNYU_ADMIN_PASSWORD": "Boundary-Root-7391!",
                "YUNYU_TRUSTED_HOSTS": "127.0.0.1,localhost,testserver",
                "YUNYU_SESSION_COOKIE_SECURE": "0",
                "YUNYU_USERS_PATH": str(root / "users.json"),
                "YUNYU_CREDITS_PATH": str(root / "credits.json"),
                "YUNYU_REVOKED_SESSIONS_PATH": str(root / "revoked.json"),
                "YUNYU_PROJECTS_PATH": str(root / "projects.json"),
                "YUNYU_PUBLISHING_PATH": str(root / "publishing.json"),
                "YUNYU_AGENT_DB_PATH": str(root / "agent.db"),
                "YUNYU_LIBRARY_ROOT": str(root / "library"),
            }
        )
        from yunyu_shortvideo_factory.app import app

        guest = TestClient(app, raise_server_exceptions=False)
        guest_startup = guest.get("/api/startup-check")
        assert guest_startup.status_code == 200, guest_startup.text
        guest_payload = guest_startup.json()
        assert guest_payload["details_available"] is False
        assert "hardware" not in guest_payload
        assert all("cpu" not in str(item.get("message") or "").lower() for item in guest_payload["checks"])

        admin = _login(app, "admin", "Boundary-Root-7391!")
        project_response = admin.post(
            "/api/projects",
            json={"name": "Adversarial Project"},
            headers={"Origin": "http://testserver"},
        )
        assert project_response.status_code == 200, project_response.text
        project_id = next(
            project["id"]
            for project in project_response.json()["projects"]
            if project["name"] == "Adversarial Project"
        )

        employee_response = admin.post(
            "/api/users",
            json={
                "username": "boundary-user",
                "phone": "13800000001",
                "password": "Worker-Root-7391!",
                "display_name": "Boundary User",
            },
            headers={"Origin": "http://testserver"},
        )
        assert employee_response.status_code == 200, employee_response.text
        employee = _login(app, "boundary-user", "Worker-Root-7391!")

        import importlib

        app_module = importlib.import_module("yunyu_shortvideo_factory.app")
        template_module = importlib.import_module("yunyu_shortvideo_factory.templates")
        original_template_store = template_module.TEMPLATE_STORE_PATH
        original_template_assets = template_module.TEMPLATE_ASSET_DIR
        original_template_data = template_module.DATA_DIR
        template_module.TEMPLATE_STORE_PATH = root / "templates.json"
        template_module.TEMPLATE_ASSET_DIR = root / "template_assets"
        template_module.DATA_DIR = root
        admin_template = template_module.create_template(
            {
                "type": "video",
                "name": "Admin owned template",
                "payload": {"storyboard": ["hook", "proof", "cta"]},
            },
            {"sub": admin.get("/api/auth/status").json()["user"]["id"], "role": "admin", "username": "admin"},
        )
        read_calls: list[str] = []
        original_read_upload_bytes = app_module._read_upload_bytes

        async def fail_if_upload_is_read(*_args, **_kwargs):
            read_calls.append("called")
            raise AssertionError("unauthorized template upload must be rejected before reading the body")

        app_module._read_upload_bytes = fail_if_upload_is_read
        try:
            denied_template_upload = employee.post(
                f"/api/templates/{admin_template['id']}/media",
                files={"file": ("oversized.mp4", b"not-read", "video/mp4")},
                headers={"Origin": "http://testserver"},
            )
            assert denied_template_upload.status_code == 400, denied_template_upload.text
            assert read_calls == [], "the upload reader was called before template ownership was checked"
        finally:
            app_module._read_upload_bytes = original_read_upload_bytes
            template_module.TEMPLATE_STORE_PATH = original_template_store
            template_module.TEMPLATE_ASSET_DIR = original_template_assets
            template_module.DATA_DIR = original_template_data

        headers = {"Origin": "http://testserver"}
        account_a_response = admin.post(
            "/api/accounts",
            json={"project_id": "yunyu", "name": "Boundary Account A", "platform": "douyin"},
            headers=headers,
        )
        assert account_a_response.status_code == 200, account_a_response.text
        account_a = account_a_response.json()
        intake = {
            "identity": {"business": "boundary business", "offer": "boundary offer"},
            "positioning": {"positioning": "boundary positioning", "style": "plain"},
            "audience": {"audience": "local customers", "conversion_path": "comment to consult"},
            "history": {"history": "new account", "baseline": "no baseline"},
            "benchmarks": {"benchmarks": "local samples", "constraints": "no fabricated data"},
        }
        completed = admin.post(f"/api/accounts/{account_a['id']}/intake", json=intake, headers=headers)
        assert completed.status_code == 200, completed.text
        series_a_response = admin.post(
            f"/api/accounts/{account_a['id']}/series",
            json={"name": "Boundary Series A"},
            headers=headers,
        )
        assert series_a_response.status_code == 200, series_a_response.text
        series_a = series_a_response.json()

        account_b_response = employee.post(
            "/api/accounts",
            json={"project_id": "yunyu", "name": "Boundary Account B", "platform": "douyin"},
            headers=headers,
        )
        assert account_b_response.status_code == 200, account_b_response.text
        account_b = account_b_response.json()
        completed = employee.post(f"/api/accounts/{account_b['id']}/intake", json=intake, headers=headers)
        assert completed.status_code == 200, completed.text

        assert employee.get("/api/agent/skills", headers=headers).status_code == 403
        assert admin.get("/api/agent/skills", headers=headers).status_code == 200
        assert employee.get("/api/agent/presets", headers=headers).status_code == 403
        assert employee.get("/api/content/rubrics", headers=headers).status_code == 403
        employee_capabilities = employee.get("/api/agent/capabilities", headers=headers)
        assert employee_capabilities.status_code == 200, employee_capabilities.text
        assert "cheat-" not in json.dumps(employee_capabilities.json(), ensure_ascii=False)
        hidden_copy_skills = employee.get("/api/copy-agent/skills", headers=headers)
        assert hidden_copy_skills.status_code == 200, hidden_copy_skills.text
        assert hidden_copy_skills.json() == {"skills": [], "sources": {"available": False}}

        oversized_script = "x" * 32_001
        for endpoint, form in (
            ("/api/script", {"topic": oversized_script, "account_id": account_b["id"]}),
            ("/api/audio", {"script": oversized_script, "account_id": account_b["id"]}),
            ("/api/generate", {"script": oversized_script, "account_id": account_b["id"]}),
        ):
            response = employee.post(endpoint, data=form, headers=headers)
            assert response.status_code == 413, (endpoint, response.text)
        oversized_batch = admin.post(
            "/api/batch/generate",
            json={
                "scripts": [oversized_script],
                "account_id": account_a["id"],
                "operating_account_id": account_a["id"],
            },
            headers=headers,
        )
        assert oversized_batch.status_code == 413, oversized_batch.text
        empty_batch = admin.post(
            "/api/batch/generate",
            json={
                "scripts": ["", {"title": "missing script"}],
                "account_id": account_a["id"],
                "operating_account_id": account_a["id"],
            },
            headers=headers,
        )
        assert empty_batch.status_code == 400, empty_batch.text
        empty_production_batch = employee.post(
            "/api/production/runs",
            json={"kind": "batch", "scripts": ["", {}], "account_id": account_b["id"]},
            headers=headers,
        )
        assert empty_production_batch.status_code == 400, empty_production_batch.text
        empty_agent = employee.post(
            "/api/agent/runs",
            json={"message": "", "account_id": account_b["id"]},
            headers=headers,
        )
        assert empty_agent.status_code == 400, empty_agent.text
        empty_compat_agent = employee.post(
            "/api/copy-agent",
            json={"content": "", "account_id": account_b["id"]},
            headers=headers,
        )
        assert empty_compat_agent.status_code == 400, empty_compat_agent.text
        for kind in ("audio", "video"):
            oversized_run = employee.post(
                "/api/production/runs",
                json={"kind": kind, "script": oversized_script, "account_id": account_b["id"]},
                headers=headers,
            )
            assert oversized_run.status_code == 413, (kind, oversized_run.text)
        oversized_production_batch = employee.post(
            "/api/production/runs",
            json={"kind": "batch", "scripts": [oversized_script], "account_id": account_b["id"]},
            headers=headers,
        )
        assert oversized_production_batch.status_code == 413, oversized_production_batch.text

        cross_thread = employee.post(
            "/api/agent/threads",
            json={"account_id": account_b["id"], "series_id": series_a["id"]},
            headers=headers,
        )
        assert cross_thread.status_code == 400, cross_thread.text

        cross_content = employee.post(
            "/api/content/items",
            json={"account_id": account_b["id"], "series_id": series_a["id"], "title": "cross-account"},
            headers=headers,
        )
        assert cross_content.status_code == 400, cross_content.text

        from yunyu_shortvideo_factory.app import agent_store

        admin_user_id = admin.get("/api/auth/status").json()["user"]["id"]
        source_run = agent_store.create_production_run(
            admin_user_id,
            "yunyu",
            "video",
            {"script": "source"},
            account_id=account_a["id"],
            series_id=series_a["id"],
        )
        cross_source = employee.post(
            "/api/production/runs",
            json={"account_id": account_b["id"], "source_run_id": source_run["id"], "kind": "video"},
            headers=headers,
        )
        assert cross_source.status_code == 400, cross_source.text

        oversized_agent = employee.post(
            "/api/agent/runs",
            json={"account_id": account_b["id"], "action": "write", "message": "x" * 32_001},
            headers=headers,
        )
        assert oversized_agent.status_code == 413, oversized_agent.text

        oversized_intake = employee.post(
            f"/api/accounts/{account_b['id']}/intake",
            json={"identity": {"business": "x" * 140_000, "offer": "offer"}},
            headers=headers,
        )
        assert oversized_intake.status_code == 400, oversized_intake.text

        employee_startup = employee.get("/api/startup-check")
        assert employee_startup.status_code == 200, employee_startup.text
        assert employee_startup.json()["details_available"] is False
        assert "hardware" not in employee_startup.json()
        assert "cpu" not in json.dumps(employee_startup.json(), ensure_ascii=False).lower()

        before = admin.get("/api/projects")
        assert before.status_code == 200, before.text
        original_project_id = before.json()["active_project_id"]

        denied = employee.post(
            "/api/projects/active",
            json={"project_id": project_id},
            headers={"Origin": "http://testserver"},
        )
        assert denied.status_code == 403, denied.text
        after_denied = admin.get("/api/projects")
        assert after_denied.status_code == 200, after_denied.text
        assert after_denied.json()["active_project_id"] == original_project_id, after_denied.text

        switched = admin.post(
            "/api/projects/active",
            json={"project_id": project_id},
            headers={"Origin": "http://testserver"},
        )
        assert switched.status_code == 200, switched.text
        assert switched.json()["active_project_id"] == project_id, switched.text
        guest.close()
        admin.close()
        employee.close()
        print("adversarial boundary verification passed")


if __name__ == "__main__":
    main()
