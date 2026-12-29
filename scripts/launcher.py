from __future__ import annotations

import base64
import ctypes
import argparse
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def path_anchor_available(path: Path) -> bool:
    if not path.is_absolute():
        return True
    return not path.anchor or Path(path.anchor).exists()


APP_NAME = "云屿短视频工厂"
BASE_URL = "http://127.0.0.1:8877"
APP_URL = f"{BASE_URL}/app?screen=monitor"
PING_URL = f"{BASE_URL}/api/ping"
HEALTH_URL = f"{BASE_URL}/api/health"
VERSION_URL = f"{BASE_URL}/api/version"
UPDATE_RESTART_URL = f"{BASE_URL}/api/update/restart"
MONITOR_URL = f"{BASE_URL}/api/monitor"
AUTH_STATUS_URL = f"{BASE_URL}/api/auth/status"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
CREATE_NEW_PROCESS_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
CREATE_BREAKAWAY_FROM_JOB = getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0)
BACKEND_CREATION_FLAGS = CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP | CREATE_BREAKAWAY_FROM_JOB
DEFAULT_SHARED_LIBRARY_ROOT = "\\\\192.168.1.100\\" + "h\u76d8\uff08\u8fd0\u8425\uff09\\" + "\u4e91\u5c7f\u77ed\u89c6\u9891\u5de5\u5382\u8d44\u6599\u5e93"
FALLBACK_MODEL_CACHE_ROOT = Path(r"E:\AI\model-cache\yunyu-shortvideo-factory") if Path("E:/").exists() else Path(__file__).resolve().parents[1] / "model_cache"
REQUESTED_MODEL_CACHE_ROOT = Path(os.environ.get("YUNYU_MODEL_CACHE_ROOT", "").strip() or FALLBACK_MODEL_CACHE_ROOT)
DEFAULT_MODEL_CACHE_ROOT = REQUESTED_MODEL_CACHE_ROOT if path_anchor_available(REQUESTED_MODEL_CACHE_ROOT) else FALLBACK_MODEL_CACHE_ROOT


def resolve_library_root(root: Path) -> Path:
    requested = Path(os.environ.get("YUNYU_LIBRARY_ROOT", "").strip() or DEFAULT_SHARED_LIBRARY_ROOT)
    try:
        requested.mkdir(parents=True, exist_ok=True)
        for name in ("\u7d20\u6750\u5e93", "\u97f3\u4e50\u5e93", "\u751f\u6210\u8bb0\u5f55\u548c\u8bd5\u542c", "\u6210\u7247\u5e93"):
            (requested / name).mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        append_log(root, f"library unavailable; using local fallback path={requested} error={type(exc).__name__}")
        return root
    return requested


def configure_urls(port: int, screen: str = "monitor") -> None:
    global BASE_URL, APP_URL, PING_URL, HEALTH_URL, VERSION_URL, UPDATE_RESTART_URL, MONITOR_URL, AUTH_STATUS_URL
    BASE_URL = f"http://127.0.0.1:{port}"
    APP_URL = f"{BASE_URL}/app?screen={screen}"
    PING_URL = f"{BASE_URL}/api/ping"
    HEALTH_URL = f"{BASE_URL}/api/health"
    VERSION_URL = f"{BASE_URL}/api/version"
    UPDATE_RESTART_URL = f"{BASE_URL}/api/update/restart"
    MONITOR_URL = f"{BASE_URL}/api/monitor"
    AUTH_STATUS_URL = f"{BASE_URL}/api/auth/status"


def is_project_root(path: Path) -> bool:
    return (path / "pyproject.toml").exists() and (path / "web" / "index.html").exists()


def find_root() -> Path:
    candidates: list[Path] = [Path.cwd()]
    if getattr(sys, "frozen", False):
        executable = Path(sys.executable).resolve()
        candidates.extend([executable.parent, executable.parent.parent])
    else:
        script = Path(__file__).resolve()
        candidates.extend([script.parent, script.parent.parent])

    for candidate in candidates:
        candidate = candidate.resolve()
        if is_project_root(candidate):
            return candidate
    raise RuntimeError("无法定位项目目录，请把启动器放在云屿短视频工厂项目目录内运行。")


def log_path(root: Path) -> Path:
    log_dir = root / "tmp"
    log_dir.mkdir(parents=True, exist_ok=True)
    return log_dir / "launcher.log"


def append_log(root: Path, message: str) -> None:
    timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
    with log_path(root).open("a", encoding="utf-8") as file:
        file.write(f"[{timestamp}] {message}\n")


def show_error(message: str) -> None:
    ctypes.windll.user32.MessageBoxW(0, message, APP_NAME, 0x10)


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def _dpapi_transform(value: str, *, decrypt: bool) -> str:
    if os.name != "nt" or not value:
        return ""
    try:
        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        if decrypt:
            raw = base64.b64decode(value.encode("ascii"), validate=True)
        else:
            raw = value.encode("utf-8")
        source = ctypes.create_string_buffer(raw)
        source_blob = _DataBlob(len(raw), ctypes.cast(source, ctypes.POINTER(ctypes.c_ubyte)))
        target_blob = _DataBlob()
        operation = crypt32.CryptUnprotectData if decrypt else crypt32.CryptProtectData
        if not operation(ctypes.byref(source_blob), None, None, None, None, 0, ctypes.byref(target_blob)):
            return ""
        try:
            result = ctypes.string_at(target_blob.pbData, target_blob.cbData)
        finally:
            kernel32.LocalFree(target_blob.pbData)
        return result.decode("utf-8") if decrypt else base64.b64encode(result).decode("ascii")
    except (OSError, ValueError, TypeError):
        return ""


def _dpapi_protect(value: str) -> str:
    return _dpapi_transform(value, decrypt=False)


def _dpapi_unprotect(value: str) -> str:
    return _dpapi_transform(value, decrypt=True)


def url_ok(url: str, timeout: float) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return response.status == 200
    except urllib.error.HTTPError:
        return False
    except (OSError, urllib.error.URLError, TimeoutError):
        return False


def health_ok(timeout: float = 1.5) -> bool:
    return url_ok(PING_URL, timeout) or url_ok(HEALTH_URL, timeout)


def get_json(url: str, timeout: float = 2.0) -> dict | None:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            if response.status != 200:
                return None
            payload = response.read().decode("utf-8", errors="replace")
            data = json.loads(payload)
            return data if isinstance(data, dict) else None
    except (OSError, ValueError, urllib.error.URLError, TimeoutError):
        return None


def get_json_for_port(port: int, path: str, timeout: float = 1.0) -> dict | None:
    return get_json(f"http://127.0.0.1:{port}{path}", timeout=timeout)


def port_open(port: int, host: str = "127.0.0.1") -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


def port_has_yunyu_service(port: int) -> bool:
    version = get_json_for_port(port, "/api/version", timeout=1.0)
    if version and ("running_version" in version or "disk_version" in version):
        return True
    auth = get_json_for_port(port, "/api/auth/status", timeout=1.0)
    if auth and {"public_mode", "authenticated"}.issubset(auth.keys()):
        return True
    return False


def choose_runtime_port(root: Path, preferred_port: int, max_tries: int = 80) -> int:
    preferred_port = max(1, min(int(preferred_port or 8877), 65535))
    if port_has_yunyu_service(preferred_port):
        append_log(root, f"port {preferred_port} already has Yunyu service; reusing it")
        return preferred_port
    if not port_open(preferred_port):
        return preferred_port
    append_log(root, f"port {preferred_port} is occupied by another service; searching for a free port")
    upper = min(65535, preferred_port + max_tries)
    for port in range(preferred_port + 1, upper + 1):
        if not port_open(port):
            append_log(root, f"selected free port {port}")
            return port
    raise RuntimeError(f"端口 {preferred_port} 到 {upper} 都被占用，请关闭其他服务后再启动。")


def post_json(url: str, payload: dict, timeout: float = 3.0) -> dict | None:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            if response.status != 200:
                return None
            body = response.read().decode("utf-8", errors="replace")
            parsed = json.loads(body)
            return parsed if isinstance(parsed, dict) else None
    except (OSError, ValueError, urllib.error.URLError, TimeoutError):
        return None


def read_disk_version(root: Path) -> str:
    try:
        text = (root / "pyproject.toml").read_text(encoding="utf-8")
    except OSError:
        return ""
    match = re.search(r'^version\s*=\s*"([^"]+)"', text, re.MULTILINE)
    return match.group(1).strip() if match else ""


def run_hidden(root: Path, args: list[str], timeout: int | None = None) -> None:
    append_log(root, "RUN " + " ".join(args))
    env = os.environ.copy()
    uv_cache = Path(env.get("UV_CACHE_DIR") or (root / "tmp" / "uv-cache"))
    if not path_anchor_available(uv_cache):
        uv_cache = root / "tmp" / "uv-cache"
    uv_cache.mkdir(parents=True, exist_ok=True)
    env["UV_CACHE_DIR"] = str(uv_cache)
    with log_path(root).open("a", encoding="utf-8") as log:
        subprocess.run(
            args,
            cwd=str(root),
            stdout=log,
            stderr=subprocess.STDOUT,
            check=True,
            timeout=timeout,
            creationflags=CREATE_NO_WINDOW,
            env=env,
        )


def ensure_environment(root: Path) -> Path:
    uv_path = shutil.which("uv")
    if not uv_path:
        raise RuntimeError("未找到 uv。请先安装 uv，或先运行原来的启动脚本完成环境安装。")

    python_path = root / ".venv" / "Scripts" / "python.exe"
    if not python_path.exists():
        run_hidden(root, [uv_path, "sync"], timeout=1800)
    else:
        probe = subprocess.run(
            [str(python_path), "-c", "import yunyu_shortvideo_factory"],
            cwd=str(root),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW,
        )
        if probe.returncode != 0:
            run_hidden(root, [uv_path, "sync"], timeout=1800)

    if not python_path.exists():
        raise RuntimeError("Python 虚拟环境创建失败，请查看 tmp\\launcher.log。")
    return python_path


def start_backend(root: Path, python_path: Path, host: str, port: int, lan_mode: bool) -> subprocess.Popen:
    server_log = root / "tmp" / "server.log"
    server_log.parent.mkdir(parents=True, exist_ok=True)
    append_log(root, "START backend")
    log = server_log.open("a", encoding="utf-8")
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    apply_model_cache_env(env)
    if lan_mode:
        env.update(ensure_lan_auth_config(root))
    args = [
        str(python_path),
        "-m",
        "uvicorn",
        "yunyu_shortvideo_factory.app:app",
        "--host",
        host,
        "--port",
        str(port),
        "--workers",
        "1",
    ]
    if env.get("YUNYU_TRUST_PROXY_HEADERS", "").strip().lower() in {"1", "true", "yes", "on"}:
        proxy_ips = env.get("YUNYU_TRUSTED_PROXY_IPS", "").strip()
        if not proxy_ips:
            raise RuntimeError("Trusted proxy headers require YUNYU_TRUSTED_PROXY_IPS.")
        args.extend(["--proxy-headers", "--forwarded-allow-ips", proxy_ips])
    else:
        # Uvicorn otherwise trusts forwarded headers from loopback by default.
        args.append("--no-proxy-headers")
    options = dict(
        cwd=str(root),
        stdout=log,
        stderr=subprocess.STDOUT,
        env=env,
    )
    try:
        return subprocess.Popen(args, creationflags=BACKEND_CREATION_FLAGS, **options)
    except OSError as exc:
        if not CREATE_BREAKAWAY_FROM_JOB or getattr(exc, "winerror", None) != 5:
            raise
        append_log(root, "process breakaway is unavailable; starting backend with standard Windows flags")
        return subprocess.Popen(args, creationflags=CREATE_NO_WINDOW, **options)


def apply_model_cache_env(env: dict[str, str]) -> None:
    cache_root = Path(env.get("YUNYU_MODEL_CACHE_ROOT") or str(DEFAULT_MODEL_CACHE_ROOT))
    if not path_anchor_available(cache_root):
        cache_root = FALLBACK_MODEL_CACHE_ROOT
    env["YUNYU_MODEL_CACHE_ROOT"] = str(cache_root)
    defaults = {
        "HF_HOME": cache_root / "huggingface",
        "HUGGINGFACE_HUB_CACHE": cache_root / "huggingface" / "hub",
        "TRANSFORMERS_CACHE": cache_root / "huggingface" / "transformers",
        "MODELSCOPE_CACHE": cache_root / "modelscope",
        "MODELSCOPE_CACHE_DIR": cache_root / "modelscope",
        "TORCH_HOME": cache_root / "torch",
        "XDG_CACHE_HOME": cache_root / "xdg",
        "WHISPER_CACHE_DIR": cache_root / "whisper",
    }
    for key, fallback in defaults.items():
        current = Path(env.get(key) or fallback)
        env[key] = str(current if path_anchor_available(current) else fallback)
    env.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
    env.setdefault("HF_HUB_DISABLE_XET", "1")


def ensure_lan_auth_config(root: Path) -> dict[str, str]:
    data_dir = root / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    config_path = data_dir / "lan_startup.env.json"
    login_note_path = data_dir / "lan_admin_login.txt"
    config: dict[str, str] = {}
    if config_path.exists():
        try:
            loaded = json.loads(config_path.read_text(encoding="utf-8-sig"))
            if isinstance(loaded, dict):
                config = {str(key): str(value) for key, value in loaded.items()}
        except (OSError, ValueError):
            config = {}

    changed = False
    if not config.get("admin_username"):
        config["admin_username"] = "admin"
        changed = True
    password = os.environ.get("YUNYU_ADMIN_PASSWORD", "").strip()
    stored_password = ""
    if config.get("admin_password_encrypted"):
        stored_password = _dpapi_unprotect(config["admin_password_encrypted"])
        if not stored_password and not password:
            raise RuntimeError("LAN 管理员密码无法由当前 Windows 用户解密。请使用创建该配置的 Windows 账户启动。")
    if not password:
        password = stored_password
    # Migrate the old plaintext field once, then remove it from disk.
    if not password and config.get("admin_password"):
        password = config["admin_password"]
    if not password:
        password = _generate_lan_password()
    if not config.get("admin_password_encrypted") or (stored_password and not secrets.compare_digest(password, stored_password)):
        encrypted_password = _dpapi_protect(password)
    else:
        encrypted_password = config["admin_password_encrypted"]
    if not encrypted_password:
        raise RuntimeError("Windows DPAPI 不可用，无法安全保存 LAN 管理员密码。请在 Windows 用户会话中启动。")
    if config.get("admin_password_encrypted") != encrypted_password or "admin_password" in config:
        config["admin_password_encrypted"] = encrypted_password
        config.pop("admin_password", None)
        changed = True
    stored_session_secret = ""
    if config.get("session_secret_encrypted"):
        stored_session_secret = _dpapi_unprotect(config["session_secret_encrypted"])
        if not stored_session_secret:
            raise RuntimeError("LAN 会话密钥无法由当前 Windows 用户解密。请使用创建该配置的 Windows 账户启动。")
    # Migrate the legacy plaintext signing key on the next trusted launch.
    if not stored_session_secret:
        stored_session_secret = str(config.get("session_secret") or "").strip()
    if not stored_session_secret:
        stored_session_secret = secrets.token_urlsafe(48)
    if not config.get("session_secret_encrypted"):
        encrypted_secret = _dpapi_protect(stored_session_secret)
        if not encrypted_secret:
            raise RuntimeError("Windows DPAPI 不可用，无法安全保存 LAN 会话密钥。请在 Windows 用户会话中启动。")
        config["session_secret_encrypted"] = encrypted_secret
        config.pop("session_secret", None)
        changed = True
    if not config.get("created_for"):
        config["created_for"] = "LAN team login on this computer"
        changed = True
    if changed:
        config["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        config_path.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")

    login_note = (
        "Yunyu Shortvideo Factory LAN admin login\n"
        "This file stays only on this computer under data/. It is excluded from Git and release packages.\n\n"
        f"Login URL: http://127.0.0.1:{BASE_URL.rsplit(':', 1)[-1]}\n"
        f"Admin username: {config['admin_username']}\n"
        "Admin password: Protected by Windows DPAPI; it is intentionally not written to this file.\n\n"
        "To display it on this computer only, run the launcher with --show-lan-password.\n"
        "After login, open Configuration Center -> User Management to create user accounts, reset passwords, or disable accounts.\n"
    )
    login_note_path.write_text(login_note, encoding="utf-8")

    trusted = ["127.0.0.1", "localhost"]
    if socket.gethostname():
        trusted.append(socket.gethostname())
    trusted.extend(_lan_ipv4_addresses())
    return {
        "YUNYU_PUBLIC_MODE": "1",
        "YUNYU_ENABLE_DOCS": "0",
        "YUNYU_SESSION_COOKIE_SECURE": "0",
        "YUNYU_ADMIN_USERNAME": config["admin_username"],
        "YUNYU_ADMIN_PASSWORD": password,
        "YUNYU_SESSION_SECRET": stored_session_secret,
        "YUNYU_TRUST_PROXY_HEADERS": "0",
        "YUNYU_TRUSTED_HOSTS": ",".join(sorted(set(item for item in trusted if item))),
        "YUNYU_LIBRARY_ROOT": str(resolve_library_root(root)),
        "YUNYU_ALLOW_LOCAL_SERVER_OPEN": "1",
    }


def _generate_lan_password() -> str:
    return "Yunyu-" + secrets.token_urlsafe(12).replace("_", "A").replace("-", "B")


def read_lan_credentials(root: Path) -> dict[str, str]:
    config_path = root / "data" / "lan_startup.env.json"
    try:
        loaded = json.loads(config_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise RuntimeError("找不到可读取的 LAN 登录配置。请先启动一次 LAN 服务。") from exc
    if not isinstance(loaded, dict):
        raise RuntimeError("LAN 登录配置格式无效。")
    password = _dpapi_unprotect(str(loaded.get("admin_password_encrypted") or ""))
    if not password:
        password = str(loaded.get("admin_password") or "")
    if not password:
        raise RuntimeError("LAN 管理员密码无法由当前 Windows 用户解密。")
    return {"username": str(loaded.get("admin_username") or "admin"), "password": password}


def _lan_ipv4_addresses() -> list[str]:
    addresses: list[str] = []
    if os.name == "nt":
        powershell = shutil.which("powershell") or shutil.which("pwsh")
        if powershell:
            try:
                result = subprocess.run(
                    [
                        powershell,
                        "-NoProfile",
                        "-Command",
                        "Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | "
                        "Where-Object { $_.AddressState -eq 'Preferred' -and $_.IPAddress -notlike '127.*' "
                        "-and $_.IPAddress -notlike '169.254.*' -and $_.IPAddress -notlike '0.*' "
                        "-and $_.IPAddress -notlike '255.*' } | Select-Object -ExpandProperty IPAddress -Unique",
                    ],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=8,
                    creationflags=CREATE_NO_WINDOW,
                    check=False,
                )
                for line in result.stdout.splitlines():
                    ip = line.strip()
                    if ip and ip not in addresses:
                        addresses.append(ip)
            except (OSError, subprocess.SubprocessError):
                pass
    try:
        hostname = socket.gethostname()
        for item in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = str(item[4][0])
            if ip.startswith(("127.", "169.254.", "0.", "255.")):
                continue
            if ip not in addresses:
                addresses.append(ip)
    except OSError:
        pass
    return addresses


def wait_for_backend(timeout_seconds: int = 300) -> bool:
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        if health_ok():
            return True
        time.sleep(0.8)
    return False


def wait_for_backend_down(state: dict[str, str | bool], timeout_seconds: int = 86400) -> bool:
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        if not health_ok(timeout=1.0):
            return True
        version_info = get_json(VERSION_URL, timeout=1.5) or {}
        update = version_info.get("update") if isinstance(version_info.get("update"), dict) else {}
        running = update.get("running", 0) if isinstance(update, dict) else 0
        queued = update.get("queued", 0) if isinstance(update, dict) else 0
        state["phase"] = f"有待更新内容，正在等待当前任务结束后自动更新。运行 {running} 个，排队 {queued} 个。"
        time.sleep(2.0)
    return False


def stop_process_by_pid(root: Path, pid: int) -> None:
    if pid <= 0:
        return
    append_log(root, f"stopping legacy backend pid={pid}")
    subprocess.run(
        ["taskkill", "/PID", str(pid), "/T", "/F"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=CREATE_NO_WINDOW,
    )


def wait_legacy_backend_idle_and_stop(root: Path, state: dict[str, str | bool], timeout_seconds: int = 86400) -> bool:
    deadline = time.time() + timeout_seconds
    last_pid = 0
    while time.time() < deadline:
        if not health_ok(timeout=1.0):
            return True
        monitor = get_json(MONITOR_URL, timeout=2.0) or {}
        process = monitor.get("process") if isinstance(monitor.get("process"), dict) else {}
        queue = monitor.get("queue") if isinstance(monitor.get("queue"), dict) else {}
        try:
            last_pid = int(process.get("pid") or last_pid or 0)
        except (TypeError, ValueError):
            last_pid = 0
        running = int(queue.get("running") or 0) if isinstance(queue, dict) else 0
        queued = int(queue.get("queued") or 0) if isinstance(queue, dict) else 0
        state["phase"] = f"检测到旧版服务，有待更新内容。正在等待当前任务结束：运行 {running} 个，排队 {queued} 个。"
        if running <= 0 and queued <= 0 and last_pid:
            stop_process_by_pid(root, last_pid)
            return wait_for_backend_down(state, timeout_seconds=60)
        time.sleep(2.0)
    return False


def request_update_if_needed(root: Path, state: dict[str, str | bool]) -> bool:
    version_info = get_json(VERSION_URL, timeout=2.0)
    if not version_info:
        disk_version = read_disk_version(root)
        legacy_monitor = get_json(MONITOR_URL, timeout=2.0)
        if not disk_version or not legacy_monitor:
            return False
        state["hold"] = True
        append_log(root, f"legacy update path requested disk={disk_version}")
        if not wait_legacy_backend_idle_and_stop(root, state):
            raise RuntimeError("检测到旧版服务和待更新内容，但等待旧服务空闲或退出超时。")
        state["hold"] = False
        return True
    running_version = str(version_info.get("running_version") or version_info.get("disk_version") or "").strip()
    disk_version = read_disk_version(root)
    if not disk_version or not running_version or disk_version == running_version:
        return False
    state["phase"] = f"检测到待更新版本 v{disk_version}，正在等待旧任务完成..."
    state["hold"] = True
    response = post_json(
        UPDATE_RESTART_URL,
        {
            "target_version": disk_version,
            "reason": f"启动器检测到项目文件已更新：v{running_version} -> v{disk_version}",
        },
        timeout=3.0,
    )
    append_log(root, f"update requested running={running_version} disk={disk_version} response={bool(response)}")
    if not response:
        state["hold"] = False
        return False
    if not wait_for_backend_down(state):
        raise RuntimeError("检测到待更新内容，但等待旧服务退出超时。请确认没有长时间卡住的生成任务。")
    state["hold"] = False
    return True


def lan_auth_restart_needed() -> bool:
    status = get_json(AUTH_STATUS_URL, timeout=2.0)
    if not status:
        return False
    return status.get("public_mode") is False


def read_loading_html(root: Path, status_url: str) -> bytes:
    loading_file = root / "web" / "loading.html"
    if loading_file.exists():
        html = loading_file.read_text(encoding="utf-8")
    else:
        html = "<!doctype html><meta charset='utf-8'><title>正在启动</title><body>正在启动云屿短视频工厂...</body>"
    html = html.replace("__TARGET_URL__", APP_URL).replace("__STATUS_URL__", status_url)
    return html.encode("utf-8")


def make_loading_handler(root: Path, state: dict[str, str | bool]):
    class LoadingHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args) -> None:  # noqa: A002
            return

        def do_GET(self) -> None:  # noqa: N802
            if self.path.startswith("/status"):
                ready = False if state.get("hold") else health_ok(timeout=1.5)
                body = json.dumps(
                    {
                        "ready": ready,
                        "phase": state.get("phase", ""),
                        "error": state.get("error", ""),
                    },
                    ensure_ascii=False,
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            body = read_loading_html(root, "/status")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return LoadingHandler


def start_loading_page(root: Path, state: dict[str, str | bool]) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_loading_handler(root, state))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    webbrowser.open(f"http://127.0.0.1:{port}/")
    return server


def ensure_desktop_shortcut(root: Path) -> None:
    script = root / "scripts" / "create_desktop_shortcut.ps1"
    if not script.exists():
        return
    powershell = shutil.which("powershell") or shutil.which("pwsh")
    if not powershell:
        return
    subprocess.run(
        [
            powershell,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script),
            "-Quiet",
            "-SkipBuild",
        ],
        cwd=str(root),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=CREATE_NO_WINDOW,
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--lan", action="store_true")
    parser.add_argument("--server-only", action="store_true")
    parser.add_argument("--port", type=int, default=8877)
    parser.add_argument("--screen", default="monitor")
    parser.add_argument("--show-lan-password", action="store_true")
    parser.add_argument("--json", action="store_true")
    return parser.parse_known_args()[0]


def main() -> int:
    args = parse_args()
    root = find_root()
    if args.show_lan_password:
        credentials = read_lan_credentials(root)
        if args.json:
            print(json.dumps(credentials, ensure_ascii=False))
        else:
            message = (
                f"LAN 管理员账号：{credentials['username']}\n"
                f"LAN 管理员密码：{credentials['password']}\n\n"
                "密码只从 Windows 受保护配置中读取，没有写入普通文本文件。"
            )
            if os.name == "nt" and hasattr(ctypes, "windll"):
                ctypes.windll.user32.MessageBoxW(0, message, APP_NAME, 0x40)
            else:
                print(message)
        return 0
    selected_port = choose_runtime_port(root, args.port)
    configure_urls(selected_port, args.screen or "monitor")
    state: dict[str, str | bool] = {"phase": "正在启动局域网服务..." if args.lan else "正在启动本地服务...", "error": ""}
    if selected_port != args.port:
        state["phase"] = f"默认端口 {args.port} 已被其他服务占用，已自动切换到 {selected_port}。"
    loading_server = None if args.server_only else start_loading_page(root, state)
    backend_process: subprocess.Popen | None = None
    try:
        if not args.server_only:
            ensure_desktop_shortcut(root)
        append_log(root, "launcher started server_only=" + str(bool(args.server_only)))

        if not health_ok():
            state["phase"] = "正在检查本地 Python 环境..."
            python_path = ensure_environment(root)
            if not health_ok():
                state["phase"] = "正在启动后端服务..."
                backend_process = start_backend(root, python_path, "0.0.0.0" if args.lan else "127.0.0.1", selected_port, args.lan)
        else:
            if request_update_if_needed(root, state):
                state["phase"] = "正在启动更新后的服务..."
                python_path = ensure_environment(root)
                backend_process = start_backend(root, python_path, "0.0.0.0" if args.lan else "127.0.0.1", selected_port, args.lan)
            elif args.lan and lan_auth_restart_needed():
                state["phase"] = "LAN auth migration: waiting for current jobs before enabling login..."
                state["hold"] = True
                append_log(root, "lan auth restart requested")
                if not wait_legacy_backend_idle_and_stop(root, state):
                    raise RuntimeError("LAN service needs login migration, but waiting for idle restart timed out.")
                state["hold"] = False
                state["phase"] = "Starting LAN service with account login..."
                python_path = ensure_environment(root)
                backend_process = start_backend(root, python_path, "0.0.0.0", selected_port, True)

        state["phase"] = "正在等待服务就绪..."
        if not wait_for_backend():
            if backend_process and backend_process.poll() is not None:
                raise RuntimeError("后端服务启动后立即退出，请查看 tmp\\server.log。")
            raise RuntimeError("后端服务启动超时，请查看 tmp\\launcher.log 和 tmp\\server.log。")

        state["phase"] = "服务已启动，正在打开页面..."
        append_log(root, "backend ready")
        if not args.server_only:
            time.sleep(3)
        return 0
    except Exception as exc:  # noqa: BLE001
        state["error"] = str(exc)
        state["phase"] = "启动失败"
        append_log(root, f"ERROR {exc}")
        show_error(f"{APP_NAME}启动失败：\n{exc}\n\n详细日志：{log_path(root)}")
        time.sleep(8)
        return 1
    finally:
        if loading_server:
            loading_server.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
