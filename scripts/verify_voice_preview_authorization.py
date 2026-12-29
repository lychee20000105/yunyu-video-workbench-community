"""Verify pending voice samples cannot be retrieved by ordinary LAN users."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
ADMIN_PASSWORD = "Saffron!4829-Voice"
EMPLOYEE_PASSWORD = "Juniper!7384-Access"


def _configure_isolated_environment(root: Path) -> None:
    os.environ.update(
        {
            "YUNYU_PUBLIC_MODE": "1",
            "YUNYU_SESSION_SECRET": "verify-voice-preview-session-secret-32",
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


def _login(client, username: str, password: str) -> None:
    response = client.post(
        "/api/auth/login",
        data={"username": username, "password": password},
        headers={"Origin": "http://testserver"},
    )
    assert response.status_code == 200, response.text
    client.headers["X-Yunyu-CSRF"] = response.json()["csrf_token"]


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="yunyu-voice-preview-") as raw_root:
        root = Path(raw_root)
        _configure_isolated_environment(root)

        from fastapi.testclient import TestClient
        import yunyu_shortvideo_factory.app as app_module
        import yunyu_shortvideo_factory.tts as tts_module

        voice_dir = root / "voices"
        profile_dir = voice_dir / "pending-voice"
        profile_dir.mkdir(parents=True)
        reference = profile_dir / "reference.wav"
        reference.write_bytes(b"RIFF\x24\x00\x00\x00WAVEfmt ")
        (profile_dir / "manifest.json").write_text(
            json.dumps({"name": "pending-voice", "reference_audio": str(reference)}),
            encoding="utf-8",
        )

        no_engine = {"ok": False, "message": "not configured"}
        with patch.object(app_module, "VOICE_DIR", voice_dir), patch.object(tts_module, "VOICE_DIR", voice_dir), patch.object(
            app_module, "voxcpm_model_status", return_value=no_engine
        ), patch.object(app_module, "doubao_voice_status", return_value=no_engine):
            with TestClient(app_module.app) as admin:
                _login(admin, "admin", ADMIN_PASSWORD)
                created = admin.post(
                    "/api/users",
                    json={
                        "username": "voice_employee",
                        "phone": "13800000041",
                        "password": EMPLOYEE_PASSWORD,
                        "display_name": "voice employee",
                    },
                )
                assert created.status_code == 200, created.text

            with TestClient(app_module.app) as employee:
                _login(employee, "voice_employee", EMPLOYEE_PASSWORD)
                catalog = employee.get("/api/voices")
                assert catalog.status_code == 200, catalog.text
                assert not any(item.get("name") == "pending-voice" for item in catalog.json()), catalog.json()

                preview = employee.get("/api/voices/pending-voice/preview")
                assert preview.status_code in {403, 404}, (preview.status_code, preview.text[:300])

            with TestClient(app_module.app) as admin:
                _login(admin, "admin", ADMIN_PASSWORD)
                preview = admin.get("/api/voices/pending-voice/preview")
                assert preview.status_code == 200, preview.text
    print("voice preview authorization verification passed")


if __name__ == "__main__":
    main()
