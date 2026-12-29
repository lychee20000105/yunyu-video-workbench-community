"""Verify every mounted public-mode route has an explicit anonymous boundary.

This test intentionally asks the running application for its route table instead
of maintaining a hand-written endpoint list. A newly added API cannot silently
skip the public authentication middleware without breaking this verification.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import requests


ROOT = Path(__file__).resolve().parents[1]
TMP = ROOT / "tmp" / "verify_route_auth_matrix"
BASE = "http://127.0.0.1:8796"
UNTRUSTED_PROXY_BASE = "http://127.0.0.1:8797"


def wait_for_server(proc: subprocess.Popen) -> None:
    deadline = time.time() + 60
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"route-matrix server exited with {proc.returncode}: {_process_error(proc)}")
        try:
            if requests.get(f"{BASE}/api/ping", timeout=2).status_code == 200:
                return
        except requests.RequestException:
            time.sleep(0.25)
    raise RuntimeError("route-matrix server did not become ready")


def wait_for_untrusted_proxy_server(proc: subprocess.Popen) -> None:
    deadline = time.time() + 60
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"proxy-boundary server exited with {proc.returncode}: {_process_error(proc)}")
        try:
            if requests.get(f"{UNTRUSTED_PROXY_BASE}/api/ping", timeout=2).status_code == 200:
                return
        except requests.RequestException:
            time.sleep(0.25)
    raise RuntimeError("proxy-boundary server did not become ready")


def route_path(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "probe", path)


def python_executable_args(*args: str) -> list[str]:
    command = [sys.executable]
    if sys.flags.no_site:
        command.append("-S")
    return [*command, *args]


def _process_error(proc: subprocess.Popen) -> str:
    if proc.stderr is None:
        return "no stderr captured"
    return proc.stderr.read().decode("utf-8", errors="replace").strip()[-1200:]


def verify() -> None:
    from starlette.requests import Request
    from yunyu_shortvideo_factory.app import _client_label, app

    public_exact = {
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
        "/web/favicon.svg",
        "/api/auth/login",
        "/api/auth/email-verification/send",
        "/api/auth/register-email",
        "/api/auth/status",
        "/api/ping",
        "/api/startup-check",
        "/api/desktop-client/update",
        "/web/loading.html",
        "/web/loading.css",
        "/web/loading.js",
    }
    public_downloads = {"/api/desktop-client/download/latest"}
    checked: list[str] = []
    for route in app.routes:
        path = getattr(route, "path", "")
        methods = sorted(getattr(route, "methods", set()) or set())
        if not path or not methods:
            continue
        for method in methods:
            if method in {"HEAD", "OPTIONS"}:
                continue
            concrete = route_path(path)
            response = requests.request(method, f"{BASE}{concrete}", allow_redirects=False, timeout=10)
            label = f"{method} {path}"
            is_public = path in public_exact or path in public_downloads or path.startswith("/api/desktop-client/download/")
            if is_public:
                assert response.status_code != 401, (label, response.status_code, response.text[:300])
            elif path == "/app" and method == "GET":
                assert response.status_code == 303, (label, response.status_code, response.text[:300])
            else:
                assert response.status_code == 401, (label, response.status_code, response.text[:300])
            checked.append(label)

    # Header spoofing must still be stopped before any public route executes.
    response = requests.get(f"{BASE}/api/ping", headers={"Host": "attacker.invalid"}, timeout=10)
    assert response.status_code == 400, response.status_code
    # A LAN service must not accept a client-controlled forwarded scheme as its
    # own origin unless it was intentionally deployed behind a trusted proxy.
    response = requests.post(
        f"{BASE}/api/auth/login",
        data={"username": "admin", "password": "verify-route-auth-matrix-owner-2026"},
        headers={
            "Origin": "https://127.0.0.1:8796",
            "X-Forwarded-Proto": "https",
        },
        timeout=10,
    )
    assert response.status_code == 400, (response.status_code, response.text)
    response = requests.post(
        f"{BASE}/api/auth/login",
        data={"username": "admin", "password": "verify-route-auth-matrix-owner-2026"},
        headers={
            "Origin": BASE,
            "X-Forwarded-For": "203.0.113.77",
        },
        timeout=10,
    )
    assert response.status_code == 400, (response.status_code, response.text)

    # Audit labels must ignore forwarding headers by default.
    request = Request({
        "type": "http",
        "method": "GET",
        "scheme": "http",
        "path": "/api/ping",
        "headers": [(b"x-forwarded-for", b"203.0.113.77")],
        "client": ("127.0.0.1", 50000),
        "server": ("127.0.0.1", 8796),
    })
    assert _client_label(request) == "127.0.0.1"
    print(f"route authentication matrix passed ({len(checked)} method-route boundaries)")

    # Public registration endpoints must still enforce same-origin requests;
    # the public middleware intentionally does not apply authenticated-session
    # CSRF checks to anonymous routes.
    for path, payload in (
        ("/api/auth/email-verification/send", {"email": "new@example.test"}),
        (
            "/api/auth/register-email",
            {
                "email": "new@example.test",
                "code": "123456",
                "password": "VerifyRoutePassword!2026",
                "password_confirmation": "VerifyRoutePassword!2026",
            },
        ),
    ):
        url = f"{BASE}{path}"
        cross_site = requests.post(url, json=payload, headers={"Origin": "https://attacker.invalid"}, timeout=10)
        assert cross_site.status_code == 403, (path, cross_site.status_code, cross_site.text[:300])
        missing_origin = requests.post(url, json=payload, timeout=10)
        assert missing_origin.status_code == 403, (path, missing_origin.status_code, missing_origin.text[:300])
        same_origin = requests.post(url, json=payload, headers={"Origin": BASE}, timeout=10)
        expected_status = 503 if path.endswith("/send") else 400
        assert same_origin.status_code == expected_status, (path, same_origin.status_code, same_origin.text[:300])
        assert "set-cookie" not in same_origin.headers, (path, same_origin.headers)
        assert same_origin.headers.get("cache-control") == "no-store", (path, same_origin.headers)

    from yunyu_shortvideo_factory.security import _request_body_limit

    assert _request_body_limit("/api/auth/email-verification/send") == 64 * 1024
    assert _request_body_limit("/api/auth/register-email") == 64 * 1024


def verify_untrusted_proxy_headers() -> None:
    """A direct peer must not gain forwarded scope just by sending headers."""
    response = requests.post(
        f"{UNTRUSTED_PROXY_BASE}/api/auth/login",
        data={"username": "admin", "password": "verify-route-auth-matrix-owner-2026"},
        headers={
            # The configured proxy is 192.0.2.44, but the actual TCP peer is
            # 127.0.0.1. Uvicorn must therefore keep the request HTTP.
            "Origin": UNTRUSTED_PROXY_BASE,
            "X-Forwarded-For": "203.0.113.77",
            "X-Forwarded-Proto": "https",
        },
        timeout=10,
    )
    assert response.status_code == 200, response.text
    assert "Secure" not in response.headers.get("set-cookie", ""), response.headers

    # A forged protocol cannot make an HTTPS Origin pass when the request did
    # not arrive through the configured reverse proxy.
    response = requests.post(
        f"{UNTRUSTED_PROXY_BASE}/api/auth/login",
        data={"username": "admin", "password": "verify-route-auth-matrix-owner-2026"},
        headers={
            "Origin": "https://127.0.0.1:8797",
            "X-Forwarded-For": "203.0.113.77",
            "X-Forwarded-Proto": "https",
        },
        timeout=10,
    )
    assert response.status_code == 403, (response.status_code, response.text)


def main() -> None:
    shutil.rmtree(TMP, ignore_errors=True)
    TMP.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env['PYTHONPATH'] = str(ROOT / 'src') + (os.pathsep + env['PYTHONPATH'] if env.get('PYTHONPATH') else '')
    env.update(
        {
            "YUNYU_PUBLIC_MODE": "1",
            "YUNYU_ENABLE_DOCS": "0",
            "YUNYU_SESSION_COOKIE_SECURE": "0",
            "YUNYU_SESSION_SECRET": "verify-route-auth-matrix-session-secret-32-chars",
            "YUNYU_ADMIN_USERNAME": "admin",
            "YUNYU_ADMIN_PASSWORD": "verify-route-auth-matrix-owner-2026",
            "YUNYU_TRUSTED_HOSTS": "127.0.0.1,localhost,testserver",
            "YUNYU_USERS_PATH": str(TMP / "users.json"),
            "YUNYU_CREDITS_PATH": str(TMP / "credits.json"),
            "YUNYU_REVOKED_SESSIONS_PATH": str(TMP / "revoked_sessions.json"),
            "YUNYU_PROJECTS_PATH": str(TMP / "projects.json"),
            "YUNYU_PUBLISHING_PATH": str(TMP / "publishing.json"),
            "YUNYU_AGENT_DB_PATH": str(TMP / "agent.db"),
            "YUNYU_LIBRARY_ROOT": str(TMP / "library"),
        }
    )
    # Import the route table under exactly the same flags as the child server.
    # FastAPI only registers docs/OpenAPI routes during application creation.
    os.environ.update(env)
    proc = subprocess.Popen(
        python_executable_args("-m", "uvicorn", "yunyu_shortvideo_factory.app:app", "--host", "127.0.0.1", "--port", "8796", "--no-proxy-headers"),
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    proxy_env = env.copy()
    proxy_env.update(
        {
            "YUNYU_TRUST_PROXY_HEADERS": "1",
            "YUNYU_TRUSTED_PROXY_IPS": "192.0.2.44",
            # Each server owns a distinct harness database so the two
            # processes do not contend on SQLite locks during startup.
            "YUNYU_AGENT_DB_PATH": str(TMP / "agent-proxy.db"),
            "YUNYU_USERS_PATH": str(TMP / "users-proxy.json"),
            "YUNYU_CREDITS_PATH": str(TMP / "credits-proxy.json"),
            "YUNYU_REVOKED_SESSIONS_PATH": str(TMP / "revoked-sessions-proxy.json"),
            "YUNYU_PROJECTS_PATH": str(TMP / "projects-proxy.json"),
            "YUNYU_PUBLISHING_PATH": str(TMP / "publishing-proxy.json"),
        }
    )
    proxy_proc = subprocess.Popen(
        python_executable_args(
            "-m",
            "uvicorn",
            "yunyu_shortvideo_factory.app:app",
            "--host",
            "127.0.0.1",
            "--port",
            "8797",
            "--proxy-headers",
            "--forwarded-allow-ips",
            "192.0.2.44",
        ),
        cwd=str(ROOT),
        env=proxy_env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    try:
        wait_for_server(proc)
        wait_for_untrusted_proxy_server(proxy_proc)
        verify()
        verify_untrusted_proxy_headers()
    finally:
        for server in (proc, proxy_proc):
            server.terminate()
        for server in (proc, proxy_proc):
            try:
                server.wait(timeout=15)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=10)
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
