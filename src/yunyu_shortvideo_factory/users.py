from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from .credits import DEFAULT_ACCOUNT_ID, normalize_account_id
from .paths import USER_STORE_PATH


USER_STORE_VERSION = 1
PASSWORD_ALGORITHM = "pbkdf2_sha256"
PASSWORD_ITERATIONS = 310_000
MIN_PASSWORD_LENGTH = 12
TEMPORARY_PASSWORD_LENGTH = 20
USER_ROLES = {"admin", "user"}
USER_STATUSES = {"active", "disabled"}
PHONE_RE = re.compile(r"^1[3-9]\d{9}$")
EMAIL_RE = re.compile(r"^[^\s@]{1,64}@[^\s@.]+(?:\.[^\s@.]+)+$")
TEMPORARY_PASSWORD_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789!@#$%*-_"
COMMON_WEAK_PASSWORDS = {
    "123456",
    "12345678",
    "123456789",
    "1234567890",
    "111111",
    "password",
    "admin123",
    "adminadmin",
    "administrator",
    "qwerty12345",
}

_LOCK = threading.RLock()


class UserError(ValueError):
    pass


def user_store_path() -> Path:
    override = os.getenv("YUNYU_USERS_PATH", "").strip()
    return Path(override) if override else USER_STORE_PATH


def normalize_username(value: str) -> str:
    raw = str(value or "").strip().lower()
    safe = "".join(ch for ch in raw if ch.isalnum() or ch in {"_", "-", ".", "@"})
    return safe[:64]


def normalize_phone_number(value: str) -> str:
    return "".join(ch for ch in str(value or "").strip() if ch.isdigit())


def normalize_email(value: str) -> str:
    return str(value or "").strip().casefold()


def validate_email(value: str) -> str:
    email = normalize_email(value)
    if len(email) > 254 or not EMAIL_RE.fullmatch(email):
        raise UserError("邮箱格式不正确。")
    return email


def validate_phone_number(value: str) -> str:
    phone = normalize_phone_number(value)
    if not PHONE_RE.match(phone):
        raise UserError("手机号格式不正确，请填写 11 位中国大陆手机号。")
    return phone


def is_phone_username(value: str) -> bool:
    return bool(PHONE_RE.match(normalize_phone_number(value)))


def generate_temporary_password(username: str = "") -> str:
    """Create a high-entropy one-time password without persisting plaintext."""
    normalized_username = normalize_username(username)
    for _ in range(8):
        characters = [
            secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ"),
            secrets.choice("abcdefghijkmnopqrstuvwxyz"),
            secrets.choice("23456789"),
            secrets.choice("!@#$%*-_"),
        ]
        characters.extend(secrets.choice(TEMPORARY_PASSWORD_ALPHABET) for _ in range(TEMPORARY_PASSWORD_LENGTH - len(characters)))
        secrets.SystemRandom().shuffle(characters)
        password = "".join(characters)
        try:
            validate_password_strength(password, normalized_username)
            return password
        except UserError:
            continue
    raise UserError("无法生成安全的临时密码，请重试。")


def bootstrap_admin_user() -> dict[str, Any] | None:
    password = os.getenv("YUNYU_ADMIN_PASSWORD", "").strip()
    if not password:
        return None
    username = normalize_username(os.getenv("YUNYU_ADMIN_USERNAME", "").strip() or "admin")
    display_name = os.getenv("YUNYU_ADMIN_DISPLAY_NAME", "").strip() or "系统管理员"
    store = UserStore()
    return store.bootstrap_admin(username, password, display_name)


def public_user(user: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(user.get("id") or ""),
        "username": str(user.get("username") or ""),
        "phone": str(user.get("phone") or ""),
        "email": normalize_email(str(user.get("email") or "")),
        "email_verified": bool(user.get("email_verified") or False),
        "display_name": str(user.get("display_name") or ""),
        "role": str(user.get("role") or "user"),
        "status": str(user.get("status") or "active"),
        "credit_account_id": str(user.get("credit_account_id") or ""),
        "must_change_password": bool(user.get("must_change_password") or False),
        "session_version": int(user.get("session_version") or 0),
        "created_at": str(user.get("created_at") or ""),
        "updated_at": str(user.get("updated_at") or ""),
        "last_login_at": str(user.get("last_login_at") or ""),
        "password_changed_at": str(user.get("password_changed_at") or ""),
    }


def validate_password_strength(password: str, username: str = "") -> None:
    value = str(password or "")
    normalized = value.strip().lower()
    if len(value) < MIN_PASSWORD_LENGTH:
        raise UserError(f"密码至少需要 {MIN_PASSWORD_LENGTH} 位。")
    if normalized in COMMON_WEAK_PASSWORDS:
        raise UserError("密码过于常见，请换一个更强的密码。")
    user = normalize_username(username)
    compact = normalize_username(normalized)
    if user and (normalized == user or user in compact):
        raise UserError("密码不能和用户名相同或包含用户名。")
    if len(set(normalized)) <= 2:
        raise UserError("密码不能明显由重复字符组成。")
    if _has_repeated_short_chunk(normalized) or _has_long_sequence(normalized):
        raise UserError("密码不能使用连续数字、字母或重复短片段。")


class UserStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path else user_store_path()

    def list_users(self) -> list[dict[str, Any]]:
        with _LOCK:
            data = self._load()
            rows = [public_user(user) for user in data.get("users", {}).values()]
            return sorted(rows, key=lambda item: (item["role"] != "admin", item["username"]))

    def get_user(self, user_id_or_username: str) -> dict[str, Any] | None:
        lookup = normalize_username(user_id_or_username)
        if not lookup:
            return None
        with _LOCK:
            data = self._load()
            users = data.get("users", {})
            if lookup in users:
                return dict(users[lookup])
            for user in users.values():
                if normalize_username(str(user.get("username") or "")) == lookup:
                    return dict(user)
        return None

    def authenticate(self, username: str, password: str) -> dict[str, Any] | None:
        normalized = normalize_username(username or os.getenv("YUNYU_ADMIN_USERNAME", "") or "admin")
        if not normalized or not password:
            return None
        with _LOCK:
            data = self._load()
            user = data.get("users", {}).get(normalized)
            if not user or str(user.get("status") or "active") != "active":
                return None
            if not _verify_password(password, str(user.get("password_hash") or "")):
                return None
            user["last_login_at"] = _now()
            user["updated_at"] = _now()
            data["users"][normalized] = user
            self._save(data)
            return public_user(user)

    def bootstrap_admin(self, username: str, password: str, display_name: str = "系统管理员") -> dict[str, Any]:
        username = normalize_username(username or "admin")
        validate_password_strength(password, username)
        with _LOCK:
            data = self._load()
            users = data.setdefault("users", {})
            now = _now()
            existing = users.get(username)
            if existing:
                changed = False
                if str(existing.get("role") or "") != "admin":
                    existing["role"] = "admin"
                    changed = True
                if str(existing.get("status") or "active") != "active":
                    existing["status"] = "active"
                    changed = True
                if not existing.get("credit_account_id"):
                    existing["credit_account_id"] = DEFAULT_ACCOUNT_ID
                    changed = True
                display = str(display_name or username).strip()[:80]
                if display and str(existing.get("display_name") or "") != display:
                    existing["display_name"] = display
                    changed = True
                if not _verify_password(password, str(existing.get("password_hash") or "")):
                    existing["password_hash"] = _hash_password(password)
                    existing["session_version"] = int(existing.get("session_version") or 0) + 1
                    changed = True
                if changed:
                    existing["updated_at"] = now
                    users[username] = existing
                    self._save(data)
                return public_user(existing)
            user = {
                "id": username,
                "username": username,
                "display_name": str(display_name or username).strip()[:80],
                "role": "admin",
                "status": "active",
                "credit_account_id": DEFAULT_ACCOUNT_ID,
                "session_version": 0,
                "password_hash": _hash_password(password),
                "created_at": now,
                "updated_at": now,
                "last_login_at": "",
            }
            users[username] = user
            self._save(data)
            return public_user(user)

    def create_user(
        self,
        username: str,
        password: str,
        *,
        display_name: str = "",
        role: str = "user",
        credit_account_id: str = "",
        phone: str = "",
        email: str = "",
        email_verified: bool = False,
        password_temporary: bool = False,
    ) -> dict[str, Any]:
        normalized = normalize_username(username)
        if not normalized:
            raise UserError("用户名不能为空，只能包含字母、数字、下划线、横线、点号或 @。")
        role = _normalize_role(role)
        phone_value = validate_phone_number(phone or normalized) if phone or is_phone_username(normalized) else ""
        email_value = validate_email(email) if email else ""
        if email_verified and not email_value:
            raise UserError("邮箱验证状态不正确。")
        if password_temporary and role == "admin":
            raise UserError("管理员账号不能使用手机号后 4 位作为临时密码。")
        temporary_password = ""
        if password_temporary:
            temporary_password = generate_temporary_password(normalized)
            password = temporary_password
        else:
            validate_password_strength(password, normalized)
        account = normalize_account_id(credit_account_id) or (DEFAULT_ACCOUNT_ID if role == "admin" else f"user_{normalized}")
        with _LOCK:
            data = self._load()
            users = data.setdefault("users", {})
            if normalized in users:
                raise UserError(f"用户已存在：{normalized}")
            if email_value and any(
                normalize_email(str(existing.get("email") or "")) == email_value
                for existing in users.values()
            ):
                raise UserError("邮箱已被使用。")
            now = _now()
            user = {
                "id": normalized,
                "username": normalized,
                "phone": phone_value,
                "email": email_value,
                "email_verified": bool(email_verified),
                "display_name": str(display_name or normalized).strip()[:80],
                "role": role,
                "status": "active",
                "credit_account_id": account,
                "session_version": 0,
                "password_hash": _hash_password(password),
                "must_change_password": bool(password_temporary),
                "created_at": now,
                "updated_at": now,
                "last_login_at": "",
                "password_changed_at": "" if password_temporary else now,
            }
            users[normalized] = user
            self._save(data)
            result = public_user(user)
            if temporary_password:
                # This value is deliberately returned once to the administrator
                # and is never stored in the user record.
                result["temporary_password"] = temporary_password
            return result

    def update_user(
        self,
        user_id: str,
        *,
        display_name: str | None = None,
        role: str | None = None,
        status: str | None = None,
        credit_account_id: str | None = None,
    ) -> dict[str, Any]:
        lookup = normalize_username(user_id)
        if not lookup:
            raise UserError("用户不存在。")
        with _LOCK:
            data = self._load()
            users = data.setdefault("users", {})
            user = users.get(lookup)
            if not user:
                raise UserError("用户不存在。")
            next_role = _normalize_role(role if role is not None else str(user.get("role") or "user"))
            next_status = _normalize_status(status if status is not None else str(user.get("status") or "active"))
            self._ensure_not_last_admin(data, lookup, next_role, next_status)
            user["role"] = next_role
            user["status"] = next_status
            if display_name is not None:
                user["display_name"] = str(display_name or user.get("username") or "").strip()[:80]
            if credit_account_id is not None:
                account = normalize_account_id(credit_account_id)
                if not account:
                    raise UserError("积分账户 ID 不能为空。")
                user["credit_account_id"] = account
            if next_role == "admin" and not user.get("credit_account_id"):
                user["credit_account_id"] = DEFAULT_ACCOUNT_ID
            user["updated_at"] = _now()
            users[lookup] = user
            self._save(data)
            return public_user(user)

    def reset_password(self, user_id: str, password: str, *, password_temporary: bool = False) -> dict[str, Any]:
        lookup = normalize_username(user_id)
        if not password_temporary:
            validate_password_strength(password, lookup)
        with _LOCK:
            data = self._load()
            users = data.setdefault("users", {})
            user = users.get(lookup)
            if not user:
                raise UserError("用户不存在。")
            temporary_password = ""
            if password_temporary:
                if str(user.get("role") or "user") == "admin":
                    raise UserError("管理员账号请设置自定义密码。")
                temporary_password = generate_temporary_password(lookup)
                password = temporary_password
                user["must_change_password"] = True
                user["password_changed_at"] = ""
            else:
                user["must_change_password"] = False
                user["password_changed_at"] = _now()
            user["password_hash"] = _hash_password(password)
            user["session_version"] = int(user.get("session_version") or 0) + 1
            user["updated_at"] = _now()
            users[lookup] = user
            self._save(data)
            result = public_user(user)
            if temporary_password:
                result["temporary_password"] = temporary_password
            return result

    def reset_to_temporary_user_password(self, user_id: str) -> dict[str, Any]:
        return self.reset_password(user_id, "", password_temporary=True)

    def change_password(self, user_id: str, current_password: str, new_password: str) -> dict[str, Any]:
        lookup = normalize_username(user_id)
        validate_password_strength(new_password, lookup)
        with _LOCK:
            data = self._load()
            users = data.setdefault("users", {})
            user = users.get(lookup)
            if not user or str(user.get("status") or "active") != "active":
                raise UserError("用户不存在或已停用。")
            if not _verify_password(current_password, str(user.get("password_hash") or "")):
                raise UserError("当前密码不正确。")
            user["password_hash"] = _hash_password(new_password)
            user["must_change_password"] = False
            user["password_changed_at"] = _now()
            user["session_version"] = int(user.get("session_version") or 0) + 1
            user["updated_at"] = _now()
            users[lookup] = user
            self._save(data)
            return public_user(user)

    def disable_user(self, user_id: str, disabled: bool = True) -> dict[str, Any]:
        return self.update_user(user_id, status="disabled" if disabled else "active")

    def _load(self) -> dict[str, Any]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            return {"version": USER_STORE_VERSION, "users": {}}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            data = {}
        if not isinstance(data, dict):
            data = {}
        data.setdefault("version", USER_STORE_VERSION)
        data.setdefault("users", {})
        return data

    def _save(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(f"{self.path.name}.{uuid4().hex}.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    def _first_active_admin(self, data: dict[str, Any]) -> dict[str, Any] | None:
        for user in data.get("users", {}).values():
            if str(user.get("role")) == "admin" and str(user.get("status") or "active") == "active":
                return user
        return None

    def _ensure_not_last_admin(self, data: dict[str, Any], user_id: str, next_role: str, next_status: str) -> None:
        users = data.get("users", {})
        active_admins = [
            user
            for user in users.values()
            if str(user.get("role")) == "admin" and str(user.get("status") or "active") == "active"
        ]
        current = users.get(user_id) or {}
        current_is_active_admin = str(current.get("role")) == "admin" and str(current.get("status") or "active") == "active"
        next_is_active_admin = next_role == "admin" and next_status == "active"
        if current_is_active_admin and not next_is_active_admin and len(active_admins) <= 1:
            raise UserError("不能停用或降级最后一个管理员。")


def _normalize_role(role: str) -> str:
    value = str(role or "user").strip().lower()
    return value if value in USER_ROLES else "user"


def _normalize_status(status: str) -> str:
    value = str(status or "active").strip().lower()
    return value if value in USER_STATUSES else "active"


def _has_repeated_short_chunk(value: str) -> bool:
    if len(value) < 12:
        return False
    for size in range(1, 5):
        if len(value) % size == 0:
            chunk = value[:size]
            if chunk and chunk * (len(value) // size) == value:
                return True
    return False


def _has_long_sequence(value: str) -> bool:
    compact = "".join(ch for ch in value.lower() if ch.isalnum())
    if len(compact) < 8:
        return False
    sequences = [
        "0123456789",
        "9876543210",
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba",
        "qwertyuiopasdfghjklzxcvbnm",
        "mnbvcxzlkjhgfdsaqpoiuytrewq",
    ]
    return any(
        sequence[index : index + 8] in compact
        for sequence in sequences
        for index in range(len(sequence) - 7)
    )


def _hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", str(password).encode("utf-8"), salt, PASSWORD_ITERATIONS)
    return "$".join(
        [
            PASSWORD_ALGORITHM,
            str(PASSWORD_ITERATIONS),
            base64.urlsafe_b64encode(salt).decode("ascii").rstrip("="),
            base64.urlsafe_b64encode(digest).decode("ascii").rstrip("="),
        ]
    )


def _verify_password(password: str, stored: str) -> bool:
    try:
        algorithm, iteration_text, salt_text, digest_text = stored.split("$", 3)
        if algorithm != PASSWORD_ALGORITHM:
            return False
        iterations = int(iteration_text)
        salt = base64.urlsafe_b64decode(_pad_b64(salt_text))
        expected = base64.urlsafe_b64decode(_pad_b64(digest_text))
        actual = hashlib.pbkdf2_hmac("sha256", str(password).encode("utf-8"), salt, iterations)
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def _pad_b64(value: str) -> bytes:
    return (value + "=" * (-len(value) % 4)).encode("ascii")


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
