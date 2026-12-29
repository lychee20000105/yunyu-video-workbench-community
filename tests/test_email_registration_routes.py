from __future__ import annotations

import atexit
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


_TEST_STATE = tempfile.TemporaryDirectory(prefix="yunyu-registration-routes-")
_TEST_ROOT = Path(_TEST_STATE.name)
atexit.register(_TEST_STATE.cleanup)
os.environ.update(
    {
        "YUNYU_PUBLIC_MODE": "1",
        "YUNYU_PUBLIC_HOST": "testserver",
        "YUNYU_TRUSTED_HOSTS": "testserver",
        "YUNYU_SESSION_SECRET": "route-test-only-session-secret-2026-10-18",
        "YUNYU_ADMIN_USERNAME": "route_test_admin",
        "YUNYU_ADMIN_PASSWORD": "RouteIntegration!2026x",
        "YUNYU_USERS_PATH": str(_TEST_ROOT / "users.json"),
        "YUNYU_REVOKED_SESSIONS_PATH": str(_TEST_ROOT / "revoked-sessions.json"),
    }
)

from fastapi.testclient import TestClient  # noqa: E402

from yunyu_shortvideo_factory import app as app_module  # noqa: E402
from yunyu_shortvideo_factory.email_registration import GENERIC_SEND_RESULT  # noqa: E402


class EmailRegistrationRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.send_verification = patch.object(
            app_module,
            "send_verification",
            return_value=GENERIC_SEND_RESULT,
        )
        self.register_verified_email = patch.object(
            app_module,
            "register_verified_email",
            return_value={"username": "person@example.test", "email_verified": True},
        )
        self.send_verification_mock = self.send_verification.start()
        self.register_verified_email_mock = self.register_verified_email.start()
        self.addCleanup(self.send_verification.stop)
        self.addCleanup(self.register_verified_email.stop)
        self.client = TestClient(app_module.app)

    def test_same_origin_registration_routes_are_public_and_do_not_issue_a_session(self) -> None:
        page = self.client.get("/register")
        self.assertEqual(page.status_code, 200)
        self.assertIn("邮箱验证码", page.text)

        headers = {"Origin": "http://testserver"}
        sent = self.client.post(
            "/api/auth/email-verification/send",
            json={"email": "person@example.test"},
            headers=headers,
        )
        self.assertEqual(sent.status_code, 200)
        self.assertEqual(sent.json(), GENERIC_SEND_RESULT)
        self.assertNotIn("set-cookie", sent.headers)

        registered = self.client.post(
            "/api/auth/register-email",
            json={
                "email": "person@example.test",
                "code": "123456",
                "password": "RouteTestPassword!2026x",
                "password_confirmation": "RouteTestPassword!2026x",
            },
            headers=headers,
        )
        self.assertEqual(registered.status_code, 200)
        self.assertEqual(registered.json()["username"], "person@example.test")
        self.assertNotIn("set-cookie", registered.headers)
        self.register_verified_email_mock.assert_called_once()

    def test_cross_site_registration_requests_are_rejected_before_service_calls(self) -> None:
        response = self.client.post(
            "/api/auth/email-verification/send",
            json={"email": "person@example.test"},
            headers={"Origin": "https://attacker.invalid"},
        )
        self.assertEqual(response.status_code, 403)
        self.send_verification_mock.assert_not_called()


if __name__ == "__main__":
    unittest.main()
