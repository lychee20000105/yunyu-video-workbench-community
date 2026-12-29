"""Privacy-conscious email verification for public account registration.

This module deliberately keeps verification state separate from the user store.
The SQLite database contains only keyed digests, timestamps, and counters; the
email address and one-time code exist only in memory while a message is sent.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import os
import re
import secrets
import smtplib
import socket
import sqlite3
import ssl
import stat
import time
from contextlib import closing
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr
from pathlib import Path
from typing import Any

from .paths import DATA_DIR
from .users import UserError, UserStore, normalize_username, validate_password_strength


CODE_TTL_SECONDS = 10 * 60
SEND_COOLDOWN_SECONDS = 60
MAX_EMAIL_SENDS_PER_DAY = 5
MAX_IP_SENDS_PER_DAY = 20
MAX_GLOBAL_EMAIL_SENDS_PER_DAY = 50
MAX_CODE_ATTEMPTS = 5
SMTP_TIMEOUT_SECONDS = 15
VERIFICATION_DB_NAME = "email_registration.sqlite3"
GENERIC_SEND_MESSAGE = "如果该邮箱可注册且请求有效，验证码将发送至邮箱。"
GENERIC_SEND_RESULT = {"ok": True, "message": GENERIC_SEND_MESSAGE}
GENERIC_REGISTER_ERROR = "注册无法完成，请检查验证码和密码要求后重试。"

_LOCAL_PART_RE = re.compile(r"^[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*$")
_DOMAIN_LABEL_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")
_DISPLAY_SENDER_RE = re.compile(r'\s*(?:"([^"\r\n]*)"|([^<>\r\n]+))\s*<([^<>\r\n]+)>\s*')


class EmailRegistrationError(RuntimeError):
    """Base class for errors that an HTTP route may safely map to a response."""


class EmailRegistrationUnavailable(EmailRegistrationError):
    """SMTP, configuration, or verification storage is unavailable."""


class EmailRegistrationRejected(EmailRegistrationError):
    """The verification challenge or registration could not be accepted."""

    def __init__(self) -> None:
        super().__init__(GENERIC_REGISTER_ERROR)


class _SMTPConfigurationError(ValueError):
    pass


def _normalize_email(value: Any) -> str | None:
    """Accept a single ASCII-local-part mailbox and return its canonical form."""
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw or len(raw) > 320 or any(ord(ch) < 33 or ord(ch) == 127 for ch in raw):
        return None
    if raw.count("@") != 1:
        return None
    local, domain = raw.rsplit("@", 1)
    if not local or len(local.encode("utf-8")) > 64 or not _LOCAL_PART_RE.fullmatch(local):
        return None
    try:
        ascii_domain = domain.encode("idna").decode("ascii").lower()
    except (UnicodeError, ValueError):
        return None
    if len(ascii_domain) > 253:
        return None
    labels = ascii_domain.split(".")
    if len(labels) < 2 or any(not _DOMAIN_LABEL_RE.fullmatch(label) for label in labels):
        return None
    normalized = f"{local.lower()}@{ascii_domain}"
    return normalized if len(normalized) <= 254 else None


def _session_hmac_key() -> bytes:
    secret = os.getenv("YUNYU_SESSION_SECRET", "")
    secret_bytes = secret.encode("utf-8")
    if len(secret_bytes) < 32:
        raise EmailRegistrationUnavailable("邮箱注册服务暂不可用，请稍后重试。")
    return hmac.new(secret_bytes, b"yunyu-email-registration-hmac-v1", hashlib.sha256).digest()


def _email_key(email: str, key: bytes) -> str:
    return hmac.new(key, b"email\0" + email.encode("ascii"), hashlib.sha256).hexdigest()


def _otp_digest(email_key: str, code: str, key: bytes) -> str:
    payload = b"otp-v1\0" + email_key.encode("ascii") + b"\0" + code.encode("ascii")
    return hmac.new(key, payload, hashlib.sha256).hexdigest()


def _ip_key(client_ip: Any, key: bytes) -> str:
    try:
        address = str(ipaddress.ip_address(str(client_ip or "").strip()))
    except ValueError:
        # Missing/untrusted client IPs share one bucket instead of bypassing limits.
        address = "unknown-client-ip"
    return hmac.new(key, b"ip\0" + address.encode("ascii"), hashlib.sha256).hexdigest()


def _safe_sender(raw: str) -> tuple[Address, str]:
    """Parse a configured From mailbox without accepting header control chars."""
    if not raw or any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        raise _SMTPConfigurationError
    value = raw.strip()
    display_name = ""
    mailbox = value
    if "<" in value or ">" in value:
        match = _DISPLAY_SENDER_RE.fullmatch(value)
        if not match:
            raise _SMTPConfigurationError
        display_name = (match.group(1) if match.group(1) is not None else match.group(2)).strip()
        mailbox = match.group(3).strip()
        if not display_name or any(ord(ch) < 32 or ord(ch) == 127 for ch in display_name):
            raise _SMTPConfigurationError
        # Reject syntactically ambiguous display names rather than trying to
        # repair malformed configuration into a different header.
        parsed_name, parsed_mailbox = parseaddr(value)
        if parsed_name != display_name or parsed_mailbox != mailbox:
            raise _SMTPConfigurationError
    normalized = _normalize_email(mailbox)
    if not normalized:
        raise _SMTPConfigurationError
    local, domain = normalized.rsplit("@", 1)
    return Address(display_name=display_name, username=local, domain=domain), normalized


def _smtp_config() -> tuple[str, int, str, str, str, Address, str]:
    host = os.getenv("YUNYU_SMTP_HOST", "").strip()
    raw_port = os.getenv("YUNYU_SMTP_PORT", "").strip()
    security = os.getenv("YUNYU_SMTP_SECURITY", "starttls").strip().lower()
    username = os.getenv("YUNYU_SMTP_USER", "")
    password = os.getenv("YUNYU_SMTP_PASSWORD", "")
    raw_sender = os.getenv("YUNYU_SMTP_FROM", "").strip()
    if (
        not host
        or not raw_port
        or not username
        or not password
        or not raw_sender
        or security not in {"starttls", "ssl"}
        or any(ord(ch) < 33 or ord(ch) == 127 for ch in host)
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in username)
    ):
        raise _SMTPConfigurationError
    try:
        port = int(raw_port, 10)
    except ValueError as exc:
        raise _SMTPConfigurationError from exc
    if not 1 <= port <= 65535:
        raise _SMTPConfigurationError
    sender, envelope_sender = _safe_sender(raw_sender)
    return host, port, security, username, password, sender, envelope_sender


def _database_path() -> Path:
    return Path(DATA_DIR) / VERIFICATION_DB_NAME


def _connect_database(path: Path | None = None) -> sqlite3.Connection:
    target = Path(path) if path is not None else _database_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(target, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(fd)
        if os.name != "nt":
            os.chmod(target, stat.S_IRUSR | stat.S_IWUSR)
        connection = sqlite3.connect(str(target), timeout=15, isolation_level=None)
        connection.execute("PRAGMA busy_timeout = 15000")
        connection.execute("PRAGMA synchronous = FULL")
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS email_verifications (
                email_key TEXT PRIMARY KEY,
                code_hmac TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                expires_at INTEGER NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,
                consumed INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS email_send_limits (
                scope TEXT NOT NULL CHECK (scope IN ('email', 'ip')),
                subject_key TEXT NOT NULL,
                last_sent_at INTEGER NOT NULL,
                day_bucket INTEGER NOT NULL,
                day_count INTEGER NOT NULL,
                PRIMARY KEY (scope, subject_key)
            );
            CREATE TABLE IF NOT EXISTS email_global_send_limits (
                singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                day_bucket INTEGER NOT NULL,
                day_count INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_email_verifications_expiry
                ON email_verifications (expires_at);
            """
        )
        return connection
    except (OSError, sqlite3.Error) as exc:
        raise EmailRegistrationUnavailable("邮箱注册服务暂不可用，请稍后重试。") from None


def _reserve_send(
    *,
    path: Path,
    email_key: str,
    ip_key: str,
    code_hmac: str,
    now: int,
) -> bool:
    connection = _connect_database(path)
    try:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute("DELETE FROM email_verifications WHERE expires_at < ? OR consumed = 1", (now - 86400,))
        connection.execute("DELETE FROM email_send_limits WHERE last_sent_at < ?", (now - 2 * 86400,))
        day_bucket = now // 86400
        entries = (
            ("email", email_key, MAX_EMAIL_SENDS_PER_DAY),
            ("ip", ip_key, MAX_IP_SENDS_PER_DAY),
        )
        existing: dict[tuple[str, str], tuple[int, int, int] | None] = {}
        for scope, subject_key, daily_limit in entries:
            row = connection.execute(
                "SELECT last_sent_at, day_bucket, day_count FROM email_send_limits WHERE scope = ? AND subject_key = ?",
                (scope, subject_key),
            ).fetchone()
            current = tuple(int(item) for item in row) if row else None
            existing[(scope, subject_key)] = current
            if current:
                last_sent_at, previous_day, previous_count = current
                if now - last_sent_at < SEND_COOLDOWN_SECONDS:
                    connection.execute("COMMIT")
                    return False
                if previous_day == day_bucket and previous_count >= daily_limit:
                    connection.execute("COMMIT")
                    return False
        global_row = connection.execute(
            "SELECT day_bucket, day_count FROM email_global_send_limits WHERE singleton = 1"
        ).fetchone()
        if (
            global_row
            and int(global_row[0]) == day_bucket
            and int(global_row[1]) >= MAX_GLOBAL_EMAIL_SENDS_PER_DAY
        ):
            connection.execute("COMMIT")
            return False
        for scope, subject_key, _ in entries:
            current = existing[(scope, subject_key)]
            count = (current[2] + 1) if current and current[1] == day_bucket else 1
            connection.execute(
                """INSERT INTO email_send_limits (scope, subject_key, last_sent_at, day_bucket, day_count)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(scope, subject_key) DO UPDATE SET
                       last_sent_at = excluded.last_sent_at,
                       day_bucket = excluded.day_bucket,
                       day_count = excluded.day_count""",
                (scope, subject_key, now, day_bucket, count),
            )
        global_count = (
            int(global_row[1]) + 1
            if global_row and int(global_row[0]) == day_bucket
            else 1
        )
        connection.execute(
            """INSERT INTO email_global_send_limits (singleton, day_bucket, day_count)
               VALUES (1, ?, ?)
               ON CONFLICT(singleton) DO UPDATE SET
                   day_bucket = excluded.day_bucket,
                   day_count = excluded.day_count""",
            (day_bucket, global_count),
        )
        connection.execute(
            """INSERT INTO email_verifications
               (email_key, code_hmac, created_at, expires_at, attempts, consumed)
               VALUES (?, ?, ?, ?, 0, 0)
               ON CONFLICT(email_key) DO UPDATE SET
                   code_hmac = excluded.code_hmac,
                   created_at = excluded.created_at,
                   expires_at = excluded.expires_at,
                   attempts = 0,
                   consumed = 0""",
            (email_key, code_hmac, now, now + CODE_TTL_SECONDS),
        )
        connection.execute("COMMIT")
        return True
    except sqlite3.Error:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        raise EmailRegistrationUnavailable("邮箱注册服务暂不可用，请稍后重试。") from None
    finally:
        connection.close()


def _remove_failed_challenge(path: Path, email_key: str, code_hmac: str) -> None:
    try:
        with closing(_connect_database(path)) as connection:
            connection.execute(
                "DELETE FROM email_verifications WHERE email_key = ? AND code_hmac = ?",
                (email_key, code_hmac),
            )
    except EmailRegistrationUnavailable:
        # The challenge expires quickly; preserve the original sanitized SMTP error.
        pass


def _send_mail(
    *,
    config: tuple[str, int, str, str, str, Address, str],
    recipient: str,
    code: str,
) -> None:
    host, port, security, username, password, sender, envelope_sender = config
    local, domain = recipient.rsplit("@", 1)
    recipient_header = Address(username=local, domain=domain)
    message = EmailMessage()
    message["Subject"] = "云屿视频工作台邮箱验证码"
    message["From"] = sender
    message["To"] = recipient_header
    message["Date"] = formatdate(localtime=False, usegmt=True)
    message["Message-ID"] = make_msgid()
    message.set_content(
        f"您好，您的云屿视频工作台邮箱验证码为：{code}\n\n"
        f"验证码 10 分钟内有效，仅可使用一次。若非本人操作，请忽略此邮件。"
    )
    try:
        if security == "ssl":
            transport = smtplib.SMTP_SSL(
                host=host,
                port=port,
                timeout=SMTP_TIMEOUT_SECONDS,
                context=ssl.create_default_context(),
            )
        else:
            transport = smtplib.SMTP(host=host, port=port, timeout=SMTP_TIMEOUT_SECONDS)
        with transport as client:
            client.ehlo()
            if security == "starttls":
                if not client.has_extn("starttls"):
                    raise smtplib.SMTPNotSupportedError("STARTTLS is required")
                client.starttls(context=ssl.create_default_context())
                client.ehlo()
            client.login(username, password)
            refused = client.send_message(
                message,
                from_addr=envelope_sender,
                to_addrs=[recipient],
            )
            if refused:
                raise smtplib.SMTPRecipientsRefused(refused)
    except (smtplib.SMTPException, OSError, socket.error, UnicodeError):
        raise EmailRegistrationUnavailable("邮箱服务暂不可用，请稍后重试。") from None


def send_verification(email: str, client_ip: str) -> dict[str, Any]:
    """Send a six-digit code while always returning the same public success text.

    Invalid addresses and rate-limited requests get the same result, preventing
    this endpoint from becoming an account-enumeration oracle. SMTP/configuration
    failures raise a sanitized service error so callers can return HTTP 503.
    """
    try:
        config = _smtp_config()
        key = _session_hmac_key()
    except _SMTPConfigurationError:
        raise EmailRegistrationUnavailable("邮箱注册暂时无法使用。请联系管理员开通账号，或稍后再试。") from None
    normalized = _normalize_email(email)
    if not normalized:
        return dict(GENERIC_SEND_RESULT)

    address_key = _email_key(normalized, key)
    source_key = _ip_key(client_ip, key)
    code = f"{secrets.randbelow(1_000_000):06d}"
    code_hmac = _otp_digest(address_key, code, key)
    now = int(time.time())
    database = _database_path()
    if not _reserve_send(
        path=database,
        email_key=address_key,
        ip_key=source_key,
        code_hmac=code_hmac,
        now=now,
    ):
        return dict(GENERIC_SEND_RESULT)
    try:
        _send_mail(config=config, recipient=normalized, code=code)
    except EmailRegistrationUnavailable:
        _remove_failed_challenge(database, address_key, code_hmac)
        raise
    return dict(GENERIC_SEND_RESULT)


def register_verified_email(email: str, code: str, password: str) -> dict[str, Any]:
    """Atomically consume a valid code and create its verified user account."""
    normalized = _normalize_email(email)
    if not normalized or not isinstance(code, str) or not isinstance(password, str):
        raise EmailRegistrationRejected()
    if normalize_username(normalized) != normalized:
        # The current user store uses usernames as lookup keys and caps them at
        # 64 characters. Never let its normalization silently merge two emails.
        raise EmailRegistrationRejected()
    if len(password) > 1024:
        raise EmailRegistrationRejected()
    # Do not let the existing 64-character username normalization silently
    # truncate an email into a different account identifier.
    try:
        validate_password_strength(password, normalized)
    except UserError:
        raise EmailRegistrationRejected() from None

    try:
        key = _session_hmac_key()
    except EmailRegistrationUnavailable:
        raise
    address_key = _email_key(normalized, key)
    supplied_code = code.strip()
    code_well_formed = len(supplied_code) == 6 and supplied_code.isascii() and supplied_code.isdigit()
    supplied_digest = _otp_digest(address_key, supplied_code if code_well_formed else "invalid-code", key)
    now = int(time.time())
    connection = _connect_database()
    try:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            "SELECT code_hmac, expires_at, attempts, consumed FROM email_verifications WHERE email_key = ?",
            (address_key,),
        ).fetchone()
        if not row:
            connection.execute("COMMIT")
            raise EmailRegistrationRejected()

        expected_digest, expires_at, attempts, consumed = row
        if consumed or int(expires_at) <= now or int(attempts) >= MAX_CODE_ATTEMPTS:
            connection.execute(
                "UPDATE email_verifications SET consumed = 1 WHERE email_key = ?",
                (address_key,),
            )
            connection.execute("COMMIT")
            raise EmailRegistrationRejected()

        if not code_well_formed or not hmac.compare_digest(str(expected_digest), supplied_digest):
            next_attempts = int(attempts) + 1
            connection.execute(
                "UPDATE email_verifications SET attempts = ?, consumed = ? WHERE email_key = ?",
                (next_attempts, int(next_attempts >= MAX_CODE_ATTEMPTS), address_key),
            )
            connection.execute("COMMIT")
            raise EmailRegistrationRejected()

        try:
            # UserStore adds these keyword arguments as part of app integration.
            user = UserStore().create_user(
                username=normalized,
                password=password,
                email=normalized,
                email_verified=True,
            )
        except UserError:
            # Collapse duplicate-account and other user-store validation failures.
            connection.execute(
                "UPDATE email_verifications SET consumed = 1 WHERE email_key = ?",
                (address_key,),
            )
            connection.execute("COMMIT")
            raise EmailRegistrationRejected() from None
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise EmailRegistrationUnavailable("邮箱注册服务暂不可用，请稍后重试。") from None

        connection.execute(
            "UPDATE email_verifications SET consumed = 1 WHERE email_key = ?",
            (address_key,),
        )
        connection.execute("COMMIT")
        return user
    except (sqlite3.Error, OSError):
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        raise EmailRegistrationUnavailable("邮箱注册服务暂不可用，请稍后重试。") from None
    finally:
        connection.close()

