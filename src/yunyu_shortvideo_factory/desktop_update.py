from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from .paths import ROOT
from .release import changelog_entry, read_project_version


DESKTOP_DIST_DIR = ROOT / "dist" / "desktop-client"
DESKTOP_MANIFEST_PATH = DESKTOP_DIST_DIR / "desktop-client-manifest.json"


def desktop_client_version() -> str:
    return read_project_version()


def installer_download_filename(version: str | None = None) -> str:
    """Return an ASCII-only public filename for browser and updater downloads."""
    value = str(version or desktop_client_version()).strip()
    return f"YunyuShortvideoFactory-Setup-{value}.exe" if value else "YunyuShortvideoFactory-Setup.exe"


def find_latest_installer(dist_dir: Path = DESKTOP_DIST_DIR) -> Path | None:
    if not dist_dir.exists():
        return None

    try:
        trusted_dist = dist_dir.resolve(strict=True)
    except OSError:
        return None

    expected_version = desktop_client_version()
    version_pattern = re.compile(rf"(?<![0-9]){re.escape(expected_version)}(?![0-9])")

    def is_publishable(path: Path) -> bool:
        if path.is_symlink() or not path.is_file():
            return False
        try:
            resolved = path.resolve(strict=True)
        except OSError:
            return False
        return (
            resolved.parent == trusted_dist
            and resolved.suffix.lower() == ".exe"
            and "setup" in resolved.name.lower()
            and version_pattern.search(resolved.stem) is not None
        )

    candidates = [
        path
        for path in dist_dir.glob("*.exe")
        if is_publishable(path)
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda item: item.stat().st_mtime)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def _installer_manifest(installer: Path | None) -> dict[str, Any]:
    """Read optional build metadata without allowing it to select a file."""
    if not installer or not DESKTOP_MANIFEST_PATH.is_file() or DESKTOP_MANIFEST_PATH.is_symlink():
        return {}
    try:
        data = json.loads(DESKTOP_MANIFEST_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    if not isinstance(data, dict) or str(data.get("filename") or "") != installer.name:
        return {}
    return data


def desktop_update_payload(current: str = "") -> dict[str, Any]:
    latest = desktop_client_version()
    installer = find_latest_installer()
    manifest = _installer_manifest(installer)
    payload: dict[str, Any] = {
        "product": "云屿短视频工厂桌面端",
        "current_version": str(current or "").strip(),
        "latest_version": latest,
        "update_available": bool(current and latest and current != latest),
        "installer_ready": installer is not None,
        "auto_update_supported": True,
        "install_mode": "silent_replace_restart",
        "installer_args_template": ["/S", "/D={install_dir}"],
        "filename": installer_download_filename(latest) if installer else "",
        "download_url": "/api/desktop-client/download/latest" if installer else "",
        "sha256": sha256_file(installer) if installer else "",
        "size_bytes": installer.stat().st_size if installer else 0,
        "built_at": str(manifest.get("built_at") or ""),
        "platform": "windows",
        "architecture": "x64",
        "requirements": ["Windows 10 或更高版本（64 位）", "安装时请按向导提示预留空间"],
        "changelog": changelog_entry(latest),
    }
    return payload
