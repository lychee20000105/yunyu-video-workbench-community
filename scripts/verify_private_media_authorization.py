"""Verify private template media and rendered files stay user/account scoped."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from unittest.mock import patch


ADMIN_PASSWORD = "Saffron!4829-Voice"
EMPLOYEE_A_PASSWORD = "Juniper!7384-Access"
EMPLOYEE_B_PASSWORD = "Cobalt!6197-Access"


def _configure(root: Path) -> None:
    os.environ.update(
        {
            "YUNYU_PUBLIC_MODE": "1",
            "YUNYU_SESSION_SECRET": "verify-private-media-session-secret-32",
            "YUNYU_ADMIN_USERNAME": "admin",
            "YUNYU_ADMIN_PASSWORD": ADMIN_PASSWORD,
            "YUNYU_SESSION_COOKIE_SECURE": "0",
            "YUNYU_TRUSTED_HOSTS": "testserver,localhost,127.0.0.1",
            "YUNYU_USERS_PATH": str(root / "users.json"),
            "YUNYU_CREDITS_PATH": str(root / "credits.json"),
            "YUNYU_REVOKED_SESSIONS_PATH": str(root / "revoked_sessions.json"),
            "YUNYU_PROJECTS_PATH": str(root / "projects.json"),
            "YUNYU_PUBLISHING_PATH": str(root / "publishing.json"),
            "YUNYU_AGENT_DB_PATH": str(root / "agent.db"),
            "YUNYU_LIBRARY_ROOT": str(root / "library"),
        }
    )


def _login(client, username: str, password: str) -> dict:
    response = client.post(
        "/api/auth/login",
        data={"username": username, "password": password},
        headers={"Origin": "http://testserver"},
    )
    assert response.status_code == 200, response.text
    client.headers["X-Yunyu-CSRF"] = response.json()["csrf_token"]
    return response.json()["user"]


def _create_ready_account(client, name: str) -> str:
    created = client.post("/api/accounts", json={"project_id": "yunyu", "name": name, "platform": "douyin"})
    assert created.status_code == 200, created.text
    account_id = str(created.json()["id"])
    sections = {
        "identity": {"business": "local business", "offer": "content service"},
        "positioning": {"positioning": "local expert", "style": "plain spoken"},
        "audience": {"audience": "local customers", "conversion_path": "comment"},
        "history": {"history": "new account", "baseline": "no data"},
        "benchmarks": {"benchmarks": "licensed references", "constraints": "small team"},
    }
    for section, values in sections.items():
        response = client.post(f"/api/accounts/{account_id}/intake", json={"payload": {section: values}})
        assert response.status_code == 200, response.text
    return account_id


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="yunyu-private-media-") as raw_root:
        root = Path(raw_root)
        _configure(root)

        from fastapi.testclient import TestClient
        import yunyu_shortvideo_factory.app as app_module
        import yunyu_shortvideo_factory.templates as template_module

        template_store = root / "templates.json"
        template_assets = root / "template-assets"
        with patch.object(template_module, "TEMPLATE_STORE_PATH", template_store), patch.object(
            template_module, "TEMPLATE_ASSET_DIR", template_assets
        ), patch.object(template_module, "DATA_DIR", root):
            with TestClient(app_module.app) as admin:
                _login(admin, "admin", ADMIN_PASSWORD)
                for username, password, phone in (
                    ("media_employee_a", EMPLOYEE_A_PASSWORD, "13800000051"),
                    ("media_employee_b", EMPLOYEE_B_PASSWORD, "13800000052"),
                ):
                    created = admin.post(
                        "/api/users",
                        json={"username": username, "phone": phone, "password": password, "display_name": username},
                    )
                    assert created.status_code == 200, created.text

            with TestClient(app_module.app) as employee_a, TestClient(app_module.app) as employee_b:
                user_a = _login(employee_a, "media_employee_a", EMPLOYEE_A_PASSWORD)
                _login(employee_b, "media_employee_b", EMPLOYEE_B_PASSWORD)
                account_a = _create_ready_account(employee_a, "private media account a")
                account_b = _create_ready_account(employee_b, "private media account b")

                template = employee_a.post(
                    "/api/templates",
                    json={"type": "video", "name": "private media template", "payload": {"storyboard": ["hook"]}},
                )
                assert template.status_code == 200, template.text
                template_id = str(template.json()["id"])
                uploaded = employee_a.post(
                    f"/api/templates/{template_id}/media",
                    files={"file": ("private.mp4", b"private-template-media", "video/mp4")},
                )
                assert uploaded.status_code == 200, uploaded.text
                assert employee_a.get(f"/api/templates/{template_id}/media").status_code == 200
                forbidden_template = employee_b.get(f"/api/templates/{template_id}/media")
                assert forbidden_template.status_code in {403, 404}, forbidden_template.text

                project = app_module.ensure_project_dirs("yunyu")
                scoped_output = project.output_dir / "运营账号" / account_a
                scoped_output.mkdir(parents=True, exist_ok=True)
                output = scoped_output / "private-render.mp4"
                output.write_bytes(b"private-rendered-video")
                (scoped_output / "private-render.mp4.json").write_text(
                    json.dumps(
                        {
                            "output": str(output),
                            "summary": "private render",
                            "user_id": str(user_a["id"]),
                            "username": "media_employee_a",
                            "operating_account_id": account_a,
                        }
                    ),
                    encoding="utf-8",
                )

                allowed = employee_a.get("/api/download/private-render.mp4", params={"account_id": account_a})
                assert allowed.status_code == 200, allowed.text
                guessed = employee_b.get("/api/download/private-render.mp4", params={"account_id": account_b})
                assert guessed.status_code in {403, 404}, guessed.text
                forged = employee_b.get("/api/download/private-render.mp4", params={"account_id": account_a})
                assert forged.status_code in {403, 404}, forged.text
                history = employee_b.get("/api/history", params={"account_id": account_b})
                assert history.status_code == 200, history.text
                assert "private-render.mp4" not in json.dumps(history.json(), ensure_ascii=False)
    print("private media authorization verification passed")


if __name__ == "__main__":
    main()
