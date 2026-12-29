from __future__ import annotations

import os
import sys
import tempfile
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import launcher  # noqa: E402


def main() -> None:
    verify_library_resolution()
    verify_bom_lan_credentials()
    verify_plaintext_session_secret_migration()
    verify_proxy_header_flags()
    calls: list[str] = []
    original_argv = sys.argv[:]
    try:
        sys.argv = ["launcher.py", "--lan", "--server-only", "--port", "8877"]

        launcher.find_root = lambda: ROOT
        launcher.choose_runtime_port = lambda root, port: port
        launcher.configure_urls = lambda port, screen="monitor": calls.append(f"configure:{port}:{screen}")
        launcher.health_ok = lambda timeout=1.5: True
        launcher.request_update_if_needed = lambda root, state: False
        launcher.lan_auth_restart_needed = lambda: False
        launcher.wait_for_backend = lambda timeout_seconds=300: True
        launcher.append_log = lambda root, message: calls.append(f"log:{message}")
        launcher.show_error = lambda message: (_ for _ in ()).throw(AssertionError(message))
        launcher.time.sleep = lambda seconds: calls.append(f"sleep:{seconds}")

        def forbidden_start_loading_page(root: Path, state: dict[str, str | bool]):
            raise AssertionError("server-only mode must not open the loading page")

        def forbidden_shortcut(root: Path) -> None:
            raise AssertionError("server-only mode must not create desktop shortcuts")

        launcher.start_loading_page = forbidden_start_loading_page
        launcher.ensure_desktop_shortcut = forbidden_shortcut

        result = launcher.main()
        assert result == 0, result
        assert any(item == "configure:8877:monitor" for item in calls), calls
        assert any("server_only=True" in item for item in calls), calls
        assert not any(item.startswith("sleep:") for item in calls), calls
    finally:
        sys.argv = original_argv

    print("OK")


def verify_library_resolution() -> None:
    original_library = os.environ.get("YUNYU_LIBRARY_ROOT")
    original_append_log = launcher.append_log
    messages: list[str] = []
    try:
        launcher.append_log = lambda root, message: messages.append(message)
        with tempfile.TemporaryDirectory(dir=ROOT / "tmp") as temp_dir:
            temp = Path(temp_dir)
            valid = temp / "library"
            os.environ["YUNYU_LIBRARY_ROOT"] = str(valid)
            assert launcher.resolve_library_root(ROOT) == valid
            assert (valid / "\u7d20\u6750\u5e93").is_dir()

            blocked = temp / "blocked"
            blocked.write_text("not a directory", encoding="utf-8")
            os.environ["YUNYU_LIBRARY_ROOT"] = str(blocked)
            assert launcher.resolve_library_root(ROOT) == ROOT
            assert any("library unavailable" in item for item in messages), messages
    finally:
        launcher.append_log = original_append_log
        if original_library is None:
            os.environ.pop("YUNYU_LIBRARY_ROOT", None)
        else:
            os.environ["YUNYU_LIBRARY_ROOT"] = original_library


def verify_bom_lan_credentials() -> None:
    original_unprotect = launcher._dpapi_unprotect
    original_protect = launcher._dpapi_protect
    try:
        launcher._dpapi_unprotect = lambda value: "verify-password" if value == "encrypted-fixture" else ""
        launcher._dpapi_protect = lambda value: "encrypted-fixture" if value == "verify-password" else ("encrypted-session" if value else "")
        with tempfile.TemporaryDirectory(dir=ROOT / "tmp") as temp_dir:
            root = Path(temp_dir)
            data_dir = root / "data"
            data_dir.mkdir()
            config_path = data_dir / "lan_startup.env.json"
            config_path.write_text(
                json.dumps({"admin_username": "verify-admin", "admin_password_encrypted": "encrypted-fixture"}),
                encoding="utf-8-sig",
            )
            credentials = launcher.read_lan_credentials(root)
            assert credentials == {"username": "verify-admin", "password": "verify-password"}
            environment = launcher.ensure_lan_auth_config(root)
            assert environment["YUNYU_ADMIN_USERNAME"] == "verify-admin"
            assert environment["YUNYU_ADMIN_PASSWORD"] == "verify-password"
    finally:
        launcher._dpapi_unprotect = original_unprotect
        launcher._dpapi_protect = original_protect


def verify_plaintext_session_secret_migration() -> None:
    original_unprotect = launcher._dpapi_unprotect
    original_protect = launcher._dpapi_protect
    try:
        launcher._dpapi_unprotect = lambda value: "verify-password" if value == "encrypted-password" else ""
        launcher._dpapi_protect = lambda value: f"encrypted:{value}"
        with tempfile.TemporaryDirectory(dir=ROOT / "tmp") as temp_dir:
            root = Path(temp_dir)
            data_dir = root / "data"
            data_dir.mkdir()
            config_path = data_dir / "lan_startup.env.json"
            config_path.write_text(
                json.dumps({
                    "admin_username": "verify-admin",
                    "admin_password_encrypted": "encrypted-password",
                    "session_secret": "legacy-session-secret",
                }),
                encoding="utf-8",
            )
            environment = launcher.ensure_lan_auth_config(root)
            stored = json.loads(config_path.read_text(encoding="utf-8"))
            assert environment["YUNYU_SESSION_SECRET"] == "legacy-session-secret"
            assert stored.get("session_secret_encrypted") == "encrypted:legacy-session-secret"
            assert "session_secret" not in stored
    finally:
        launcher._dpapi_unprotect = original_unprotect
        launcher._dpapi_protect = original_protect


def verify_proxy_header_flags() -> None:
    original_popen = launcher.subprocess.Popen
    original_lan_config = launcher.ensure_lan_auth_config
    captured: list[list[str]] = []

    class FakeProcess:
        pass

    try:
        launcher.ensure_lan_auth_config = lambda root: {}
        launcher.subprocess.Popen = lambda args, **kwargs: (captured.append(args) or FakeProcess())
        with tempfile.TemporaryDirectory(dir=ROOT / "tmp") as temp_dir:
            root = Path(temp_dir)
            python_path = root / "python.exe"
            python_path.write_text("", encoding="utf-8")
            launcher.start_backend(root, python_path, "127.0.0.1", 8877, True)
            assert "--no-proxy-headers" in captured[-1], captured[-1]
    finally:
        launcher.subprocess.Popen = original_popen
        launcher.ensure_lan_auth_config = original_lan_config


if __name__ == "__main__":
    main()
