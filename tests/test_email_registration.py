from __future__ import annotations

import os
import sqlite3
import smtplib
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import MagicMock, patch

from yunyu_shortvideo_factory import email_registration as registration
from yunyu_shortvideo_factory.users import UserStore


class EmailRegistrationServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        self.data_dir = self.root / "data"
        self.data_dir.mkdir()
        self.users_file = self.root / "users.json"
        self.env = patch.dict(
            os.environ,
            {
                "YUNYU_SESSION_SECRET": "test-only-session-secret-with-at-least-32-bytes",
                "YUNYU_USERS_PATH": str(self.users_file),
            },
        )
        self.env.start()
        self.addCleanup(self.env.stop)
        self.data_patch = patch.object(registration, "DATA_DIR", self.data_dir)
        self.data_patch.start()
        self.addCleanup(self.data_patch.stop)
        self.smtp_config = patch.object(
            registration,
            "_smtp_config",
            return_value=("smtp.invalid", 587, "starttls", "user", "secret", None, "user@example.test"),
        )
        self.smtp_config.start()
        self.addCleanup(self.smtp_config.stop)

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def _send_code(self, email: str = "new.person@example.test") -> str:
        with patch.object(registration, "_send_mail") as send_mail:
            result = registration.send_verification(email, "203.0.113.8")
        self.assertEqual(result, registration.GENERIC_SEND_RESULT)
        send_mail.assert_called_once()
        return send_mail.call_args.kwargs["code"]

    def test_send_response_is_generic_and_storage_contains_only_keyed_digests(self) -> None:
        email = "new.person@example.test"
        code = self._send_code(email)
        database = registration._database_path()
        with closing(sqlite3.connect(database)) as connection:
            row = connection.execute(
                "SELECT email_key, code_hmac FROM email_verifications"
            ).fetchone()
        self.assertIsNotNone(row)
        self.assertNotIn(email.encode(), database.read_bytes())
        self.assertNotIn(code.encode(), database.read_bytes())
        self.assertEqual(len(row[0]), 64)
        self.assertEqual(len(row[1]), 64)

    def test_invalid_address_and_rate_limited_resend_return_same_generic_response(self) -> None:
        with patch.object(registration, "_send_mail") as send_mail:
            invalid = registration.send_verification("not-an-email", "203.0.113.8")
            first = registration.send_verification("new.person@example.test", "203.0.113.8")
            throttled = registration.send_verification("new.person@example.test", "203.0.113.8")
        self.assertEqual(invalid, first)
        self.assertEqual(first, throttled)
        self.assertEqual(send_mail.call_count, 1)

    def test_ip_daily_limit_is_shared_across_distinct_addresses(self) -> None:
        with (
            patch.object(registration, "MAX_IP_SENDS_PER_DAY", 2),
            patch.object(registration.time, "time", side_effect=[100_000, 100_061, 100_122]),
            patch.object(registration, "_send_mail") as send_mail,
        ):
            first = registration.send_verification("first@example.test", "203.0.113.8")
            second = registration.send_verification("second@example.test", "203.0.113.8")
            third = registration.send_verification("third@example.test", "203.0.113.8")
        self.assertEqual(first, second)
        self.assertEqual(second, third)
        self.assertEqual(send_mail.call_count, 2)

    def test_global_daily_limit_caps_sends_across_distinct_addresses_and_ips(self) -> None:
        with (
            patch.object(registration, "MAX_GLOBAL_EMAIL_SENDS_PER_DAY", 2),
            patch.object(registration.time, "time", side_effect=[100_000, 100_061, 100_122]),
            patch.object(registration, "_send_mail") as send_mail,
        ):
            first = registration.send_verification("first@example.test", "203.0.113.8")
            second = registration.send_verification("second@example.test", "203.0.113.9")
            third = registration.send_verification("third@example.test", "203.0.113.10")
        self.assertEqual(first, registration.GENERIC_SEND_RESULT)
        self.assertEqual(second, registration.GENERIC_SEND_RESULT)
        self.assertEqual(third, registration.GENERIC_SEND_RESULT)
        self.assertEqual(send_mail.call_count, 2)

    def test_smtp_failure_removes_challenge_and_returns_sanitized_error(self) -> None:
        with patch.object(smtplib, "SMTP", side_effect=OSError("secret SMTP detail")):
            with self.assertRaises(registration.EmailRegistrationUnavailable) as caught:
                registration.send_verification("new.person@example.test", "203.0.113.8")
        self.assertNotIn("secret SMTP detail", str(caught.exception))
        with closing(sqlite3.connect(registration._database_path())) as connection:
            count = connection.execute("SELECT COUNT(*) FROM email_verifications").fetchone()[0]
        self.assertEqual(count, 0)

    def test_unconfigured_smtp_returns_actionable_registration_error(self) -> None:
        with patch.object(registration, "_smtp_config", side_effect=registration._SMTPConfigurationError):
            with self.assertRaises(registration.EmailRegistrationUnavailable) as caught:
                registration.send_verification("new.person@example.test", "203.0.113.8")
        self.assertIn("联系管理员", str(caught.exception))
        self.assertIn("稍后再试", str(caught.exception))
        self.assertNotIn("smtp.qq.com", str(caught.exception))

    def test_mail_transport_refuses_to_send_without_starttls(self) -> None:
        fake_client = MagicMock()
        fake_client.has_extn.return_value = False
        fake_smtp = MagicMock()
        fake_smtp.return_value.__enter__.return_value = fake_client
        config = (
            "smtp.example.test",
            587,
            "starttls",
            "sender@example.test",
            "test-secret",
            registration.Address(username="sender", domain="example.test"),
            "sender@example.test",
        )
        with patch.object(registration.smtplib, "SMTP", fake_smtp):
            with self.assertRaises(registration.EmailRegistrationUnavailable):
                registration._send_mail(config=config, recipient="person@example.test", code="123456")
        fake_client.starttls.assert_not_called()
        fake_client.login.assert_not_called()
        fake_client.send_message.assert_not_called()

    def test_qq_implicit_tls_transport_uses_smtp_ssl_without_starttls_upgrade(self) -> None:
        fake_client = MagicMock()
        fake_client.send_message.return_value = {}
        fake_ssl = MagicMock()
        fake_ssl.return_value.__enter__.return_value = fake_client
        config = (
            "smtp.qq.com",
            465,
            "ssl",
            "sender@qq.com",
            "test-secret",
            registration.Address(username="sender", domain="qq.com"),
            "sender@qq.com",
        )
        with patch.object(registration.smtplib, "SMTP_SSL", fake_ssl):
            registration._send_mail(config=config, recipient="person@example.test", code="123456")
        fake_ssl.assert_called_once()
        fake_client.starttls.assert_not_called()
        fake_client.login.assert_called_once_with("sender@qq.com", "test-secret")
        fake_client.send_message.assert_called_once()

    def test_successful_registration_creates_verified_regular_user_and_code_is_single_use(self) -> None:
        email = "new.person@example.test"
        code = self._send_code(email)
        user = registration.register_verified_email(email, code, "RiverDesk!2026z")
        self.assertEqual(user["username"], email)
        self.assertEqual(user["email"], email)
        self.assertTrue(user["email_verified"])
        self.assertEqual(user["role"], "user")
        self.assertEqual(user["status"], "active")
        self.assertIsNotNone(UserStore(self.users_file).authenticate(email, "RiverDesk!2026z"))
        with self.assertRaises(registration.EmailRegistrationRejected):
            registration.register_verified_email(email, code, "RiverDesk!2026z")

    def test_wrong_codes_are_limited_and_invalidate_the_challenge(self) -> None:
        email = "new.person@example.test"
        code = self._send_code(email)
        for _ in range(registration.MAX_CODE_ATTEMPTS):
            with self.assertRaises(registration.EmailRegistrationRejected):
                registration.register_verified_email(email, "000000" if code != "000000" else "000001", "RiverDesk!2026z")
        with self.assertRaises(registration.EmailRegistrationRejected):
            registration.register_verified_email(email, code, "RiverDesk!2026z")
        self.assertFalse(self.users_file.exists())

    def test_expired_code_cannot_create_user(self) -> None:
        email = "new.person@example.test"
        code = self._send_code(email)
        with closing(sqlite3.connect(registration._database_path())) as connection:
            connection.execute("UPDATE email_verifications SET expires_at = 1")
            connection.commit()
        with self.assertRaises(registration.EmailRegistrationRejected):
            registration.register_verified_email(email, code, "RiverDesk!2026z")
        self.assertFalse(self.users_file.exists())

    def test_weak_password_does_not_consume_valid_code(self) -> None:
        email = "new.person@example.test"
        code = self._send_code(email)
        with self.assertRaises(registration.EmailRegistrationRejected):
            registration.register_verified_email(email, code, "short")
        user = registration.register_verified_email(email, code, "RiverDesk!2026z")
        self.assertTrue(user["email_verified"])

    def test_duplicate_email_registration_fails_without_creating_second_user(self) -> None:
        existing = UserStore(self.users_file).create_user(
            "already.exists", "RiverDesk!2026z", email="new.person@example.test"
        )
        self.assertEqual(existing["email"], "new.person@example.test")
        code = self._send_code()
        with self.assertRaises(registration.EmailRegistrationRejected):
            registration.register_verified_email("new.person@example.test", code, "OtherRiver!2027x")
        self.assertEqual(len(UserStore(self.users_file).list_users()), 1)
        with self.assertRaises(registration.EmailRegistrationRejected):
            registration.register_verified_email("new.person@example.test", code, "OtherRiver!2027x")


if __name__ == "__main__":
    unittest.main()
