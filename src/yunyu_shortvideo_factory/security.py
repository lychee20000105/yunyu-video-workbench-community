from __future__ import annotations

import base64
import asyncio
import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import shutil
import sqlite3
import threading
import time
from pathlib import Path
from urllib.parse import quote, urlparse

from fastapi import HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.middleware.base import BaseHTTPMiddleware

from .credits import DEFAULT_ACCOUNT_ID
from .paths import DATA_DIR, REVOKED_SESSION_PATH
from .users import UserError, UserStore, bootstrap_admin_user, public_user, validate_password_strength


SESSION_COOKIE = "yunyu_session"
CSRF_HEADER = "X-Yunyu-CSRF"
REVOKED_SESSION_STORE_VERSION = 1
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
PUBLIC_PATHS = {
    "/",
    "/login",
    "/register",
    "/download",
    "/web/home.css",
    "/web/home.js",
    "/web/download.css",
    "/web/download.js",
    "/web/register.css",
    "/web/register.js",
    "/web/login.js",
    "/web/favicon.svg",
    "/api/auth/login",
    "/api/auth/email-verification/send",
    "/api/auth/register-email",
    "/api/auth/status",
    "/api/ping",
    "/api/startup-check",
    "/api/desktop-client/update",
    "/web/loading.html",
}
PASSWORD_CHANGE_ALLOWED_PATHS = {
    "/app",
    "/api/auth/status",
    "/api/auth/change-password",
    "/api/auth/logout",
}

# JSON and small form endpoints must be bounded before FastAPI parses a body.
# Upload routes get explicit, larger ceilings so legitimate media workflows stay
# available without leaving the LAN service open to unbounded request bodies.
_SMALL_REQUEST_LIMIT = 1024 * 1024
_AUTH_REQUEST_LIMIT = 64 * 1024
_DATA_IMPORT_LIMIT = 26 * 1024 * 1024

_LOGIN_LOCK = threading.RLock()
_LOGIN_FAILURES: dict[str, list[float]] = {}
_SESSION_LOCK = threading.RLock()
_REVOKED_SESSION_IDS: dict[str, int] = {}


def env_flag(name: str, default: bool = False) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


def public_mode() -> bool:
    return env_flag("YUNYU_PUBLIC_MODE", False)


def trusted_proxy_headers_enabled() -> bool:
    """Allow forwarded headers only behind an explicitly trusted reverse proxy."""
    return env_flag("YUNYU_TRUST_PROXY_HEADERS", False)


def trusted_proxy_ips() -> tuple[str, ...]:
    """Validate the exact proxy IPs passed to Uvicorn's trust allowlist."""
    raw = os.getenv("YUNYU_TRUSTED_PROXY_IPS", "").strip()
    if not raw:
        return ()
    addresses: list[str] = []
    for value in raw.split(","):
        candidate = value.strip()
        if not candidate or candidate == "*":
            raise ValueError("YUNYU_TRUSTED_PROXY_IPS must contain explicit IP addresses.")
        try:
            normalized = str(ipaddress.ip_address(candidate))
        except ValueError as exc:
            raise ValueError("YUNYU_TRUSTED_PROXY_IPS must contain only IP addresses.") from exc
        if normalized not in addresses:
            addresses.append(normalized)
    return tuple(addresses)


def allow_insecure_remote_mode() -> bool:
    """Explicit compatibility switch for the legacy no-login LAN mode."""
    return env_flag("YUNYU_ALLOW_INSECURE_REMOTE", False)


def public_docs_enabled() -> bool:
    return env_flag("YUNYU_ENABLE_DOCS", not public_mode())


def session_cookie_secure() -> bool:
    return env_flag("YUNYU_SESSION_COOKIE_SECURE", public_mode())


def session_ttl_seconds(*, remember: bool = False) -> int:
    if remember:
        raw = os.getenv("YUNYU_REMEMBER_SESSION_TTL_SECONDS", "").strip()
        try:
            return max(900, min(int(raw or "2592000"), 2592000))
        except ValueError:
            return 2592000
    raw = os.getenv("YUNYU_SESSION_TTL_SECONDS", "").strip()
    try:
        return max(900, min(int(raw or "43200"), 604800))
    except ValueError:
        return 43200


def admin_api_token() -> str:
    return os.getenv("YUNYU_ADMIN_API_TOKEN", "").strip()


def validate_public_security_config() -> None:
    if trusted_proxy_headers_enabled():
        try:
            if not trusted_proxy_ips():
                raise ValueError("YUNYU_TRUSTED_PROXY_IPS is empty.")
        except ValueError as exc:
            raise RuntimeError("YUNYU_TRUST_PROXY_HEADERS requires explicit valid YUNYU_TRUSTED_PROXY_IPS values.") from exc
    if not public_mode():
        return
    if os.getenv("YUNYU_TEST_MODE", "").strip().lower() in {"1", "true", "yes", "on"}:
        data_root = os.getenv("YUNYU_DATA_ROOT", "").strip()
        if not data_root or not Path(data_root).is_absolute():
            raise RuntimeError("测试模式必须设置绝对路径 YUNYU_DATA_ROOT，禁止写入真实数据目录。")
    secret = os.getenv("YUNYU_SESSION_SECRET", "")
    if len(secret) < 32:
        raise RuntimeError("公网模式必须设置至少 32 位的 YUNYU_SESSION_SECRET。")
    admin_password = os.getenv("YUNYU_ADMIN_PASSWORD", "").strip()
    if not admin_password:
        raise RuntimeError("公网模式必须设置 YUNYU_ADMIN_PASSWORD。")
    try:
        validate_password_strength(admin_password, os.getenv("YUNYU_ADMIN_USERNAME", "admin"))
    except UserError as exc:
        raise RuntimeError(f"公网模式 YUNYU_ADMIN_PASSWORD 不符合强度要求：{exc}") from exc
    token = admin_api_token()
    if token and len(token) < 32:
        raise RuntimeError("公网模式 YUNYU_ADMIN_API_TOKEN 设置后至少需要 32 位。")


def trusted_hosts() -> list[str]:
    raw = os.getenv("YUNYU_TRUSTED_HOSTS", "").strip()
    if raw:
        return [item.strip() for item in raw.split(",") if item.strip()]
    if public_mode():
        configured = os.getenv("YUNYU_PUBLIC_HOST", "").strip()
        return ["127.0.0.1", "localhost", "testserver", configured] if configured else ["127.0.0.1", "localhost", "testserver"]
    return []


def bootstrap_auth_store() -> dict | None:
    return bootstrap_admin_user()


def create_session(user: dict | None = None, *, remember: bool = False) -> tuple[str, dict]:
    now = int(time.time())
    user = user or {
        "id": "admin",
        "username": "admin",
        "display_name": "系统管理员",
        "role": "admin",
        "credit_account_id": DEFAULT_ACCOUNT_ID,
    }
    payload = {
        "sub": str(user.get("id") or user.get("username") or "admin"),
        "username": str(user.get("username") or user.get("id") or "admin"),
        "display_name": str(user.get("display_name") or user.get("username") or "admin"),
        "role": str(user.get("role") or "user"),
        "status": str(user.get("status") or "active"),
        "credit_account_id": str(user.get("credit_account_id") or DEFAULT_ACCOUNT_ID),
        "must_change_password": bool(user.get("must_change_password") or False),
        "sv": int(user.get("session_version") or 0),
        "sid": secrets.token_urlsafe(18),
        "iat": now,
        "exp": now + session_ttl_seconds(remember=remember),
        "csrf": secrets.token_urlsafe(24),
    }
    encoded = _b64_json(payload)
    signature = _sign(encoded)
    return f"{encoded}.{signature}", payload


def login_user(username: str, password: str, *, remember: bool = False) -> tuple[str, dict] | None:
    bootstrap_auth_store()
    user = UserStore().authenticate(username, password)
    if not user:
        return None
    return create_session(user, remember=remember)


def login_rate_limit_key(request: Request, username: str) -> str:
    host = request.client.host if request.client else "unknown"
    normalized = "".join(ch for ch in str(username or "").strip().lower() if ch.isalnum() or ch in {"_", "-", ".", "@"})
    return f"user:{host}:{normalized or 'unknown'}"


def login_ip_rate_limit_key(request: Request) -> str:
    host = request.client.host if request.client else "unknown"
    return f"ip:{host}"


def check_login_rate_limit(*keys: str) -> None:
    if not public_mode():
        return
    now = time.time()
    window = _login_rate_window_seconds()
    with _LOGIN_LOCK:
        _prune_login_failures(now, window)
        for key in keys:
            attempts = [stamp for stamp in _LOGIN_FAILURES.get(key, []) if now - stamp < window]
            _LOGIN_FAILURES[key] = attempts
            if len(attempts) >= _login_limit_for_key(key):
                raise HTTPException(429, f"Too many failed login attempts. Try again in {int(window // 60)} minutes.")


def record_login_failure(*keys: str) -> None:
    if not public_mode():
        return
    now = time.time()
    window = _login_rate_window_seconds()
    with _LOGIN_LOCK:
        _prune_login_failures(now, window)
        for key in keys:
            attempts = [stamp for stamp in _LOGIN_FAILURES.get(key, []) if now - stamp < window]
            attempts.append(now)
            _LOGIN_FAILURES[key] = attempts
        _cap_login_failure_keys()


def record_login_success(*keys: str) -> None:
    if not public_mode():
        return
    with _LOGIN_LOCK:
        for key in keys:
            _LOGIN_FAILURES.pop(key, None)


def revoke_session(context: dict | None) -> None:
    if not context:
        return
    sid = str(context.get("sid") or "").strip()
    if not sid:
        return
    exp = int(context.get("exp") or 0)
    with _SESSION_LOCK:
        _load_revoked_sessions()
        _prune_revoked_sessions()
        _REVOKED_SESSION_IDS[sid] = exp
        _save_revoked_sessions()


def require_same_origin_request(request: Request) -> None:
    if not public_mode():
        return
    allowed = set(_allowed_origins(request))
    origin = str(request.headers.get("origin") or "").strip().rstrip("/")
    if origin:
        if origin not in allowed:
            raise HTTPException(403, "Cross-site auth request blocked.")
        return
    referer = str(request.headers.get("referer") or "").strip()
    if referer:
        parsed = urlparse(referer)
        referer_origin = f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme and parsed.netloc else ""
        if referer_origin.rstrip("/") not in allowed:
            raise HTTPException(403, "Cross-site auth request blocked.")
        return
    raise HTTPException(403, "Auth request requires same-origin Origin or Referer header.")


def auth_context(request: Request) -> dict | None:
    bearer = _bearer_token(request)
    token = admin_api_token()
    if bearer and token and hmac.compare_digest(bearer, token):
        return _admin_bearer_context()
    cookie = request.cookies.get(SESSION_COOKIE, "")
    context = _decode_session(cookie)
    if context and _session_is_revoked(context):
        return None
    if context and not _session_user_still_allowed(context):
        return None
    return context


def local_admin_context() -> dict:
    return {
        "type": "local",
        "sub": "local_admin",
        "username": "local",
        "display_name": "本机管理员",
        "role": "admin",
        "credit_account_id": DEFAULT_ACCOUNT_ID,
        "csrf": "",
        "exp": 0,
    }


def require_admin_context(request: Request) -> dict:
    context = auth_context(request) if public_mode() else local_admin_context()
    if not context:
        raise HTTPException(401, "未登录。")
    if str(context.get("role") or "") != "admin":
        raise HTTPException(403, "需要管理员权限。")
    return context


def verify_admin_password(password: str) -> bool:
    expected = os.getenv("YUNYU_ADMIN_PASSWORD", "")
    return bool(expected) and hmac.compare_digest(password, expected)


def set_session_cookie(response: Response, token: str, *, remember: bool = False) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=session_ttl_seconds(remember=remember),
        httponly=True,
        secure=session_cookie_secure(),
        samesite="lax",
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/")


def csrf_token_for_request(request: Request) -> str:
    context = auth_context(request)
    return str((context or {}).get("csrf") or "")


def safe_next_path(raw: str) -> str:
    value = str(raw or "").strip()
    if not value.startswith("/") or value.startswith("//") or "\\" in value:
        return "/app"
    if any(ch in value for ch in "\"'<>") or any(ord(ch) < 32 for ch in value):
        return "/app"
    if value.startswith("/login") or value.startswith("/api/auth"):
        return "/app"
    return value


def desktop_features_allowed() -> bool:
    return not public_mode() or env_flag("YUNYU_ALLOW_SERVER_OPEN", False)


def max_upload_bytes(kind: str) -> int:
    defaults_mb = {
        "voice": 100,
        "material": 2048,
        "template": 512,
    }
    env_name = f"YUNYU_MAX_{kind.upper()}_UPLOAD_MB"
    raw = os.getenv(env_name, "").strip()
    try:
        mb = int(raw or str(defaults_mb.get(kind, 512)))
    except ValueError:
        mb = defaults_mb.get(kind, 512)
    return max(1, min(mb, 10240)) * 1024 * 1024


class PublicSecurityMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):  # type: ignore[override]
        has_forwarded_headers = any(
            request.headers.get(name)
            for name in ("x-forwarded-for", "x-forwarded-proto", "x-forwarded-host", "forwarded")
        )
        # Uvicorn is the single trust point when proxy support is enabled. It
        # rewrites request scope only for --forwarded-allow-ips peers; app code
        # below never consumes raw forwarded headers directly.
        if has_forwarded_headers and not trusted_proxy_headers_enabled():
            return _secured_response(JSONResponse({"detail": "Forwarded headers are not accepted by this deployment."}, status_code=400))
        if not public_mode() and not _is_local_client(request) and not allow_insecure_remote_mode():
            return _secured_response(JSONResponse(
                {"detail": "本机免登录模式只允许本机访问。局域网访问请使用带登录的 LAN 启动方式。"},
                status_code=403,
            ))
        if public_mode() and not _is_public_path(request.url.path):
            context = auth_context(request)
            if not context:
                return _secured_response(_unauthenticated_response(request))
            if bool(context.get("must_change_password")) and not _password_change_path_allowed(request.url.path):
                return _secured_response(JSONResponse(
                    {
                        "detail": "首次登录后必须先修改临时密码，才能继续使用工作台。",
                        "code": "password_change_required",
                    },
                    status_code=403,
                ))
            if request.method.upper() not in SAFE_METHODS and context.get("type") == "session":
                expected = str(context.get("csrf") or "")
                provided = request.headers.get(CSRF_HEADER, "")
                if not expected or not provided or not hmac.compare_digest(provided, expected):
                    return _secured_response(JSONResponse({"detail": "CSRF 校验失败，请刷新页面后重试。"}, status_code=403))
        body_error = _request_body_error(request)
        if body_error:
            return _secured_response(body_error)
        reservation: str | None = None
        upload_profile = _upload_profile(request.url.path) if request.method.upper() in {"POST", "PUT", "PATCH"} else None
        if upload_profile:
            raw_length = str(request.headers.get("content-length") or "").strip()
            if not raw_length.isdigit():
                return _secured_response(JSONResponse(
                    {"detail": "上传请求必须携带有效的 Content-Length，无法安全校验存储额度。"},
                    status_code=411,
                ))
            kind, roots = upload_profile
            try:
                reservation = await asyncio.to_thread(_reserve_upload_space, kind, roots, int(raw_length))
            except UploadQuotaExceeded as exc:
                return _secured_response(JSONResponse({"detail": str(exc)}, status_code=413))
            except InsufficientDiskSpace as exc:
                return _secured_response(JSONResponse({"detail": str(exc)}, status_code=507))
        try:
            response = await call_next(request)
        finally:
            if reservation:
                await asyncio.to_thread(_release_upload_reservation, reservation)
        return _secured_response(response)


class UploadQuotaExceeded(RuntimeError):
    pass


class InsufficientDiskSpace(RuntimeError):
    pass


def _upload_profile(path: str) -> tuple[str, tuple[Path, ...]] | None:
    if path in {"/api/materials", "/api/shortvideo/roughcut/transcribe", "/api/shortvideo/benchmark/extract"}:
        try:
            from .projects import project_paths, registered_project_ids

            roots = tuple(
                project_paths(project_id).video_library_dir
                for project_id in sorted(registered_project_ids())
            )
        except Exception:
            roots = ()
        return "material", _unique_paths(roots)
    if path in {"/api/voices", "/api/voices/update"}:
        from .paths import VOICE_DIR

        return "voice", (VOICE_DIR,)
    if path.startswith("/api/templates/") and path.endswith("/media"):
        from .templates import TEMPLATE_ASSET_DIR

        return "template", (TEMPLATE_ASSET_DIR,)
    return None


def _unique_paths(paths: tuple[Path, ...]) -> tuple[Path, ...]:
    unique: dict[str, Path] = {}
    for path in paths:
        try:
            resolved = Path(path).resolve(strict=False)
        except (OSError, RuntimeError):
            continue
        unique[str(resolved).casefold()] = resolved
    return tuple(unique.values())


def _upload_storage_limit(kind: str) -> int:
    defaults_gb = {"material": 200, "voice": 10, "template": 20}
    raw = os.getenv(f"YUNYU_MAX_{kind.upper()}_STORAGE_GB", "").strip()
    try:
        gb = int(raw or defaults_gb[kind])
    except (ValueError, KeyError):
        gb = defaults_gb.get(kind, 20)
    return max(1, min(gb, 10000)) * 1024**3


def _upload_min_free_bytes() -> int:
    raw = os.getenv("YUNYU_UPLOAD_MIN_FREE_GB", "2").strip()
    try:
        gb = int(raw)
    except ValueError:
        gb = 2
    return max(0, min(gb, 100)) * 1024**3


def _directory_bytes(roots: tuple[Path, ...]) -> int:
    total = 0
    for root in roots:
        if not root.exists() or root.is_symlink():
            continue
        for current, directories, filenames in os.walk(root, followlinks=False):
            current_path = Path(current)
            directories[:] = [name for name in directories if not (current_path / name).is_symlink()]
            for name in filenames:
                path = current_path / name
                if name.endswith(".upload") or path.is_symlink():
                    continue
                try:
                    if path.is_file():
                        total += path.stat().st_size
                except OSError:
                    continue
    return total


def _disk_usage_path(roots: tuple[Path, ...]) -> Path:
    for root in roots:
        candidate = root
        while not candidate.exists() and candidate != candidate.parent:
            candidate = candidate.parent
        if candidate.exists():
            return candidate
    return DATA_DIR


def _reserve_upload_space(kind: str, roots: tuple[Path, ...], request_bytes: int) -> str:
    """Reserve upload capacity transactionally so concurrent workers share limits."""
    if request_bytes <= 0:
        raise UploadQuotaExceeded("上传请求大小无效。")
    db_path = DATA_DIR / "upload_reservations.sqlite3"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    token = secrets.token_hex(24)
    now = int(time.time())
    conn = sqlite3.connect(db_path, timeout=30)
    try:
        conn.execute("PRAGMA busy_timeout=30000")
        conn.execute("CREATE TABLE IF NOT EXISTS upload_reservations (token TEXT PRIMARY KEY, kind TEXT NOT NULL, bytes INTEGER NOT NULL, expires_at INTEGER NOT NULL)")
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM upload_reservations WHERE expires_at < ?", (now,))
        kind_inflight = int(conn.execute(
            "SELECT COALESCE(SUM(bytes), 0) FROM upload_reservations WHERE kind = ?", (kind,)
        ).fetchone()[0])
        all_inflight = int(conn.execute(
            "SELECT COALESCE(SUM(bytes), 0) FROM upload_reservations"
        ).fetchone()[0])
        current_bytes = _directory_bytes(roots)
        if current_bytes + kind_inflight + request_bytes > _upload_storage_limit(kind):
            conn.rollback()
            raise UploadQuotaExceeded(f"{kind} 类上传会超过服务器存储额度，请清理旧文件或调整 YUNYU_MAX_{kind.upper()}_STORAGE_GB。")
        usage = shutil.disk_usage(_disk_usage_path(roots))
        if usage.free < all_inflight + request_bytes + _upload_min_free_bytes():
            conn.rollback()
            raise InsufficientDiskSpace("服务器剩余磁盘空间不足，上传已暂停以保护现有数据。")
        conn.execute(
            "INSERT INTO upload_reservations(token, kind, bytes, expires_at) VALUES(?, ?, ?, ?)",
            (token, kind, request_bytes, now + 6 * 60 * 60),
        )
        conn.commit()
        return token
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        raise
    finally:
        conn.close()


def _release_upload_reservation(token: str) -> None:
    db_path = DATA_DIR / "upload_reservations.sqlite3"
    if not db_path.exists():
        return
    conn = sqlite3.connect(db_path, timeout=30)
    try:
        conn.execute("PRAGMA busy_timeout=30000")
        conn.execute("DELETE FROM upload_reservations WHERE token = ?", (token,))
        conn.commit()
    finally:
        conn.close()


def _is_local_client(request: Request) -> bool:
    host = str(request.client.host if request.client else "").strip().lower().rstrip(".")
    if host in {"localhost", "testclient", "testserver"}:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _unauthenticated_response(request: Request) -> Response:
    if request.method.upper() == "GET" and not request.url.path.startswith("/api/"):
        next_path = quote(str(request.url.path or "/"), safe="/")
        return RedirectResponse(f"/login?next={next_path}", status_code=303)
    return JSONResponse({"detail": "未登录，请先访问 /login。"}, status_code=401)


def _apply_security_headers(response: Response) -> None:
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if public_mode():
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; "
            "script-src 'self'; "
            "style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob:; "
            "media-src 'self' blob:; "
            "connect-src 'self'; "
            "object-src 'none'; "
            "base-uri 'self'; "
            "frame-ancestors 'none'",
        )
        if 200 <= response.status_code < 400 or response.status_code in {401, 403}:
            response.headers["Cache-Control"] = "no-store"
        if os.getenv("YUNYU_HTTPS_ONLY", "1").strip().lower() not in {"0", "false", "no", "off"}:
            response.headers.setdefault("Strict-Transport-Security", "max-age=15552000; includeSubDomains")


def _secured_response(response: Response) -> Response:
    _apply_security_headers(response)
    return response


def _is_public_path(path: str) -> bool:
    if path in PUBLIC_PATHS:
        return True
    if path == "/api/desktop-client/download/latest":
        return True
    if path.startswith("/api/desktop-client/download/"):
        return True
    if path.startswith("/favicon"):
        return True
    if path in {"/web/download.css", "/web/download.js", "/web/favicon.svg"}:
        return True
    return False


def _password_change_path_allowed(path: str) -> bool:
    return path in PASSWORD_CHANGE_ALLOWED_PATHS or path.startswith("/web/") or path.startswith("/favicon")


def _request_body_limit(path: str) -> int:
    if path in {
        "/login",
        "/api/auth/login",
        "/api/auth/email-verification/send",
        "/api/auth/register-email",
    }:
        return _AUTH_REQUEST_LIMIT
    if path in {"/api/content/import/analyze", "/api/content/import/commit"}:
        return _DATA_IMPORT_LIMIT
    if path in {"/api/materials", "/api/shortvideo/roughcut/transcribe", "/api/shortvideo/benchmark/extract"}:
        return _multipart_request_limit("material", default_mb=4096)
    if path in {"/api/voices", "/api/voices/update", "/api/voices/transcribe"}:
        return _multipart_request_limit("voice", default_mb=128)
    if path.startswith("/api/templates/") and path.endswith("/media"):
        return _multipart_request_limit("template", default_mb=576)
    if path == "/api/templates/bundle/import":
        return 64 * 1024 * 1024
    return _SMALL_REQUEST_LIMIT


def _multipart_request_limit(kind: str, *, default_mb: int) -> int:
    raw = os.getenv(f"YUNYU_MAX_{kind.upper()}_REQUEST_MB", "").strip()
    try:
        requested_mb = int(raw or str(default_mb))
    except ValueError:
        requested_mb = default_mb
    # Keep a single hostile request below 10 GiB even if the environment is
    # accidentally configured with an excessive value.
    return max(1, min(requested_mb, 10 * 1024)) * 1024 * 1024


def _request_body_error(request: Request) -> JSONResponse | None:
    if request.method.upper() in SAFE_METHODS:
        return None
    transfer_encoding = str(request.headers.get("transfer-encoding") or "").strip().lower()
    if transfer_encoding and transfer_encoding != "identity":
        return JSONResponse(
            {"detail": "请求必须携带有效的 Content-Length，不能使用分块传输。"},
            status_code=411,
        )
    raw_length = str(request.headers.get("content-length") or "").strip()
    if not raw_length:
        return None
    if not raw_length.isdigit():
        return JSONResponse({"detail": "Content-Length 无效。"}, status_code=400)
    if int(raw_length) > _request_body_limit(request.url.path):
        return JSONResponse({"detail": "请求体超过此接口允许的大小。"}, status_code=413)
    return None


def _allowed_origins(request: Request) -> list[str]:
    origins: list[str] = []
    raw = os.getenv("YUNYU_ALLOWED_ORIGINS", "").strip()
    if raw:
        origins.extend(item.strip().rstrip("/") for item in raw.split(",") if item.strip())
    host = request.headers.get("host", "").strip()
    if host:
        scheme = request.url.scheme or "http"
        origins.append(f"{scheme}://{host}")
    return sorted(set(origins))


def _login_max_failures() -> int:
    raw = os.getenv("YUNYU_LOGIN_MAX_FAILURES", "").strip()
    try:
        return max(3, min(int(raw or "8"), 50))
    except ValueError:
        return 8


def _login_rate_window_seconds() -> int:
    raw = os.getenv("YUNYU_LOGIN_WINDOW_SECONDS", "").strip()
    try:
        return max(60, min(int(raw or "900"), 86400))
    except ValueError:
        return 900


def _login_ip_max_failures() -> int:
    raw = os.getenv("YUNYU_LOGIN_IP_MAX_FAILURES", "").strip()
    try:
        return max(_login_max_failures(), min(int(raw or str(_login_max_failures() * 5)), 500))
    except ValueError:
        return _login_max_failures() * 5


def _login_max_keys() -> int:
    raw = os.getenv("YUNYU_LOGIN_MAX_KEYS", "").strip()
    try:
        return max(128, min(int(raw or "2048"), 20000))
    except ValueError:
        return 2048


def _login_limit_for_key(key: str) -> int:
    return _login_ip_max_failures() if key.startswith("ip:") else _login_max_failures()


def _prune_login_failures(now: float, window: int) -> None:
    expired = []
    for key, attempts in _LOGIN_FAILURES.items():
        fresh = [stamp for stamp in attempts if now - stamp < window]
        if fresh:
            _LOGIN_FAILURES[key] = fresh
        else:
            expired.append(key)
    for key in expired:
        _LOGIN_FAILURES.pop(key, None)


def _cap_login_failure_keys() -> None:
    limit = _login_max_keys()
    if len(_LOGIN_FAILURES) <= limit:
        return
    ordered = sorted(_LOGIN_FAILURES.items(), key=lambda item: max(item[1]) if item[1] else 0)
    for key, _attempts in ordered[: len(_LOGIN_FAILURES) - limit]:
        _LOGIN_FAILURES.pop(key, None)


def _bearer_token(request: Request) -> str:
    header = request.headers.get("Authorization", "").strip()
    if not header.lower().startswith("bearer "):
        return ""
    return header[7:].strip()


def _decode_session(token: str) -> dict | None:
    if not token or "." not in token:
        return None
    encoded, signature = token.rsplit(".", 1)
    if not hmac.compare_digest(signature, _sign(encoded)):
        return None
    try:
        payload = json.loads(base64.urlsafe_b64decode(_pad_b64(encoded)).decode("utf-8"))
    except Exception:
        return None
    if int(payload.get("exp") or 0) < int(time.time()):
        return None
    if not payload.get("sub") or not payload.get("username"):
        return None
    payload["type"] = "session"
    return payload


def _session_user_still_allowed(context: dict) -> bool:
    user = UserStore().get_user(str(context.get("sub") or context.get("username") or ""))
    if not user:
        return False
    if str(user.get("status") or "active") != "active":
        return False
    if str(user.get("role") or "user") != str(context.get("role") or "user"):
        return False
    if int(user.get("session_version") or 0) != int(context.get("sv") or 0):
        return False
    context.update(public_user(user))
    context["sub"] = user.get("id") or user.get("username") or context.get("sub")
    context["type"] = "session"
    return True


def _session_is_revoked(context: dict) -> bool:
    sid = str(context.get("sid") or "").strip()
    if not sid:
        return False
    with _SESSION_LOCK:
        _load_revoked_sessions()
        if _prune_revoked_sessions():
            _save_revoked_sessions()
        return sid in _REVOKED_SESSION_IDS


def _prune_revoked_sessions() -> bool:
    now = int(time.time())
    expired = [sid for sid, exp in _REVOKED_SESSION_IDS.items() if exp and exp < now]
    for sid in expired:
        _REVOKED_SESSION_IDS.pop(sid, None)
    return bool(expired)


def _revoked_sessions_path():
    override = os.getenv("YUNYU_REVOKED_SESSIONS_PATH", "").strip()
    return REVOKED_SESSION_PATH if not override else Path(override)


def _load_revoked_sessions() -> None:
    path = _revoked_sessions_path()
    if not path.exists():
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return
    revoked = data.get("revoked") if isinstance(data, dict) else {}
    if not isinstance(revoked, dict):
        return
    for sid, exp in revoked.items():
        sid_text = str(sid or "").strip()
        if not sid_text:
            continue
        try:
            _REVOKED_SESSION_IDS[sid_text] = int(exp or 0)
        except (TypeError, ValueError):
            continue


def _save_revoked_sessions() -> None:
    path = _revoked_sessions_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{secrets.token_hex(8)}.tmp")
    payload = {
        "version": REVOKED_SESSION_STORE_VERSION,
        "revoked": dict(sorted(_REVOKED_SESSION_IDS.items())),
    }
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _admin_bearer_context() -> dict:
    return {
        "type": "bearer",
        "sub": "admin_token",
        "username": "admin_token",
        "display_name": "Admin API Token",
        "role": "admin",
        "credit_account_id": DEFAULT_ACCOUNT_ID,
        "csrf": "",
        "exp": 0,
    }


def _b64_json(payload: dict) -> str:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _pad_b64(value: str) -> bytes:
    return (value + "=" * (-len(value) % 4)).encode("ascii")


def _sign(value: str) -> str:
    secret = os.getenv("YUNYU_SESSION_SECRET", "")
    if not secret and not public_mode():
        secret = "local-development-session-secret"
    digest = hmac.new(secret.encode("utf-8"), value.encode("ascii"), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
