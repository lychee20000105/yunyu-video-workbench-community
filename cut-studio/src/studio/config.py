"""Private settings and path checks for the local Studio service."""

from __future__ import annotations

import fcntl
import json
import os
import shutil
import stat
import warnings
import subprocess
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, BinaryIO
from urllib.parse import urlsplit

from .models import VLM
from .processes import tool_environment


_DEFAULTS: dict[str, Any] = {
    "vlm": {
        "provider": "local",
        "base_url": "",
        "model": VLM.repo,
        "api_key": "",
    },
    "copy": {
        "persona": "云屿摄影工作室主理人，真实真诚、克制不浮夸，常拍婚礼跟拍、周岁生日与活动纪实，擅长用拍摄细节与客户真实反馈建立信任。",
        "default_endpoint_id": "",
        "custom_banned_words": "",
        "link_parser": {"base_url": "", "api_key": ""},
    },
    "providers": {
        "aliyun_bailian": {"api_key": "", "base_url": ""},
        "minimax": {"api_key": "", "base_url": "https://api.minimax.io"},
        "fish_audio": {"api_key": "", "base_url": "https://api.fish.audio"},
        "doubao": {"api_key": "", "base_url": "https://openspeech.bytedance.com"},
    },
}


def default_data_dir() -> Path:
    """Resolve the configured data store or the default beside the checkout."""
    override = os.environ.get("STUDIO_DATA_DIR")
    path = Path(override).expanduser() if override else Path(__file__).parents[2] / "data"
    return path.resolve()


def _contains_directory(ancestor: Path, path: Path) -> bool:
    """Compare directory identities, including case and normalization aliases."""
    try:
        identity = ancestor.stat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    for directory in (path, *path.parents):
        try:
            if os.path.samestat(identity, directory.stat()):
                return True
        except (FileNotFoundError, NotADirectoryError):
            continue
    return False


def validate_root(path: str | Path, data_dir: Path) -> Path:
    """Accept external sources and the built-in inbox for uploaded originals."""
    try:
        root = Path(path).expanduser().resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ValueError("素材目录不存在或无法访问。") from exc
    if not root.is_dir():
        raise ValueError("素材来源必须是一个目录。")
    try:
        data = Path(data_dir).resolve()
        inbox = data / "imports"
        if root == inbox or (not inbox.is_symlink() and inbox.is_dir() and root.samefile(inbox)):
            return inbox
        overlaps = (
            root.is_relative_to(data) or data.is_relative_to(root)
            or _contains_directory(data, root) or _contains_directory(root, data)
        )
    except OSError as exc:
        raise ValueError("无法确认素材目录与工作台数据目录的位置。") from exc
    if overlaps:
        raise ValueError("素材目录与工作台数据目录不能重叠。")
    return root


def managed_directory(data_dir: Path, name: str, *, create: bool = False) -> Path:
    directory = data_dir / name
    if directory.is_symlink() or (directory.exists() and not directory.is_dir()):
        raise ValueError("工作台的受管目录无效。")
    if create:
        directory.mkdir(mode=0o700, exist_ok=True)
    if directory.resolve() != directory:
        raise ValueError("工作台的受管目录无效。")
    return directory


def upload_filename(name: str | None, suffixes: set[str] | frozenset[str]) -> str:
    if (
        not name or name.startswith(".") or "/" in name or "\\" in name
        or any(ord(character) < 32 or ord(character) == 127 for character in name)
        or len(os.fsencode(name)) > 255
    ):
        raise ValueError("文件名无效。")
    if Path(name).suffix.casefold() not in suffixes:
        raise ValueError(f"文件后缀须为 {'、'.join(sorted(suffixes))}。")
    return name


@contextmanager
def atomic_writer(destination: Path, *, prefix: str | None = None, suffix: str = "", sync: bool = False) -> Iterator[BinaryIO]:
    """Publish the completed temporary file on success, replacing its destination."""
    with NamedTemporaryFile(dir=destination.parent, prefix=prefix, suffix=suffix, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            yield stream
            stream.flush()
            if sync:
                os.fsync(stream.fileno())
            temporary.replace(destination)
        finally:
            temporary.unlink(missing_ok=True)


def save_upload(source: BinaryIO, destination: Path) -> None:
    """Publish a complete upload without replacing an existing file."""
    with NamedTemporaryFile(dir=destination.parent, prefix=".upload-", suffix=".part") as spool:
        shutil.copyfileobj(source, spool)
        if not spool.tell():
            raise ValueError("上传文件不能为空。")
        spool.flush()
        os.link(spool.name, destination, follow_symlinks=False)


def validate_base_url(value: str) -> str:
    """Validate a configurable API base URL without including it in errors."""
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        raise ValueError("API 基准地址格式无效。") from None
    if (
        parts.scheme not in {"http", "https"}
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or parts.query
        or parts.fragment
        or port == 0
        or any(character.isspace() or ord(character) < 32 for character in value)
    ):
        raise ValueError("API 基准地址必须使用 HTTP(S)，且不含凭据、查询或片段。")
    return value.rstrip("/")


def _open_private(path: Path, flags: int) -> int:
    descriptor = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            raise OSError("工作台的数据文件必须是普通文件。")
        if stat.S_IMODE(info.st_mode) != 0o600:
            os.fchmod(descriptor, 0o600)
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


@contextmanager
def _private_lock(path: Path) -> Iterator[int]:
    descriptor = _open_private(path, os.O_RDWR | os.O_CREAT)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield descriptor
    finally:
        os.close(descriptor)


def _merge_config(
    current: dict[str, Any],
    patch: Mapping[str, Any],
    defaults: dict[str, Any],
    *,
    preserve_empty_secrets: bool,
) -> dict[str, Any]:
    merged = deepcopy(current)
    for name, value in patch.items():
        if name not in defaults:
            raise ValueError("配置包含不支持的字段。")
        default = defaults[name]
        if isinstance(default, dict) and isinstance(value, Mapping):
            merged[name] = _merge_config(
                current[name], value, default, preserve_empty_secrets=preserve_empty_secrets
            )
        elif isinstance(default, str) and isinstance(value, str):
            value = value.strip()
            if name == "api_key" and preserve_empty_secrets and not value:
                continue
            if name == "base_url" and value:
                value = validate_base_url(value)
            if name == "provider" and value not in {"local", "openai_compatible"}:
                raise ValueError("VLM 类型必须是 local 或 openai_compatible。")
            merged[name] = value
        else:
            raise ValueError("配置字段类型无效。")
    return merged


def _public(settings: Mapping[str, Any]) -> dict[str, Any]:
    result = {}
    for key, value in settings.items():
        if key == "api_key":
            result["has_api_key"] = bool(value)
        else:
            result[key] = _public(value) if isinstance(value, dict) else value
    return result


class SettingsStore:
    def __init__(self, data_dir: str | Path):
        self.data_dir = Path(data_dir).expanduser().resolve()
        self.path = self.data_dir / "config.json"
        self._lock_path = self.data_dir / ".config.lock"

    def private(self) -> dict[str, Any]:
        """Return a fresh internal snapshot with credentials for provider calls."""
        try:
            descriptor = _open_private(self.path, os.O_RDONLY)
        except FileNotFoundError:
            return deepcopy(_DEFAULTS)
        try:
            with os.fdopen(descriptor, encoding="utf-8") as stream:
                values = json.load(stream)
            if not isinstance(values, dict):
                raise ValueError("配置必须是 JSON 对象。")
            settings = _merge_config(_DEFAULTS, values, _DEFAULTS, preserve_empty_secrets=False)
            vlm = settings["vlm"]
            if vlm["provider"] == "local":
                vlm["model"] = vlm["model"] or VLM.repo
                if "Qwen2.5-VL-3B-Instruct" in vlm["model"]:
                    warnings.warn("正在兼容旧版 3B 视觉模型，请核对商用许可并切换到 7B。", UserWarning, stacklevel=2)
            return settings
        except (ValueError, UnicodeError):
            raise ValueError("工作台配置文件格式无效。") from None

    def public(self) -> dict[str, Any]:
        return _public(self.private())

    def update(self, patch: Mapping[str, Any]) -> dict[str, Any]:
        """Apply a partial update under a process lock and return its public view."""
        if not isinstance(patch, Mapping):
            raise ValueError("配置更新必须是 JSON 对象。")
        self.data_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
        with _private_lock(self._lock_path):
            values = _merge_config(self.private(), patch, _DEFAULTS, preserve_empty_secrets=True)
            self._write(values)
            return _public(values)

    def clear_default_llm_endpoint(self, endpoint_id: str) -> None:
        with _private_lock(self._lock_path):
            values = self.private()
            if values["copy"]["default_endpoint_id"] == endpoint_id:
                values["copy"]["default_endpoint_id"] = ""
                self._write(values)

    def _write(self, values: dict[str, Any]) -> None:
        with atomic_writer(self.path, prefix=".config-", sync=True) as stream:
            content = json.dumps(values, ensure_ascii=False, indent=2) + "\n"
            stream.write(content.encode("utf-8"))


def public_voice_endpoint(row: Any) -> dict[str, Any]:
    """Limit endpoint responses to metadata; request headers and templates are private."""
    endpoint = dict(row)
    return {
        "id": endpoint["id"],
        "name": endpoint["name"],
        "protocol": endpoint["protocol"],
        "base_url": validate_base_url(endpoint["base_url"]),
        "model_name": endpoint["model_name"],
        "created_at": endpoint["created_at"],
        "has_api_key": bool(endpoint.get("api_key")),
    }


def public_llm_endpoint(row: Any) -> dict[str, Any]:
    """Expose the same public metadata fields as a voice endpoint."""
    endpoint = public_voice_endpoint(row)
    endpoint["region"] = row["region"]
    key = row["api_key"]
    if key:
        for field in ("name", "base_url", "model_name"):
            endpoint[field] = endpoint[field].replace(key, "[已脱敏]")
    return endpoint


def pick_folder() -> Path | None:
    """Open the macOS directory picker for a user-initiated API request."""
    result = subprocess.run(
        ["/usr/bin/osascript", "-e", 'POSIX path of (choose folder with prompt "选择素材目录")'],
        capture_output=True,
        text=True,
        timeout=180,
        env=tool_environment(default_path=""),
    )
    if result.returncode:
        if "(-128)" in result.stderr:
            return None
        raise RuntimeError(f"macOS 目录选择失败（{result.returncode}）。")
    chosen = result.stdout.rstrip("\n")
    return Path(chosen) if chosen else None
