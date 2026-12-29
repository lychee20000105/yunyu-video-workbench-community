#!/usr/bin/env python3
"""Deploy the checksum-verified Concat release on Apple Silicon without sudo."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import platform
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from .config import default_data_dir
from .processes import media_binary, tool_environment


REPOSITORY = "https://github.com/jub0t/Concat"
LATEST = f"{REPOSITORY}/releases/latest"
VERSION = re.compile(r"\d+\.\d+\.\d+")
CHECKSUM_LINE = re.compile(r"([0-9a-fA-F]{64})[ \t]+\*?([^\r\n]+)")


class InstallError(RuntimeError):
    pass


def application_directories() -> tuple[Path, Path]:
    return Path("/Applications"), Path.home() / "Applications"


def bundle_version(app: Path) -> str | None:
    try:
        with (app / "Contents/Info.plist").open("rb") as stream:
            info = plistlib.load(stream)
        version = info.get("CFBundleShortVersionString", "")
        executable = app / "Contents/MacOS/concat"
        if VERSION.fullmatch(version) and executable.is_file() and os.access(executable, os.X_OK):
            return version
    except (OSError, plistlib.InvalidFileException, ValueError, TypeError, AttributeError):
        pass
    return None


def version_key(version: str) -> tuple[int, ...]:
    return tuple(map(int, version.split(".")))


def describe_concat() -> dict:
    found = []
    for directory in application_directories():
        app = directory / "Concat.app"
        if version := bundle_version(app):
            found.append((version, app))
    if found:
        version, app = max(found, key=lambda candidate: version_key(candidate[0]))
        return {"installed": True, "version": version, "app_path": str(app)}
    return {"installed": False, "version": None, "app_path": None}


def command(program: str, *args: str | Path, timeout: int = 120) -> str:
    result = subprocess.run(
        [media_binary(program), *(str(arg) for arg in args)],
        env=tool_environment(),
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if result.returncode:
        detail = result.stderr.strip() or result.stdout.strip()
        raise InstallError(f"{Path(program).name} 退出码 {result.returncode}：{detail}")
    return result.stdout


def latest_version() -> str:
    headers = command(
        "/usr/bin/curl", "-q", "--silent", "--show-error", "--fail", "--head",
        "--proto", "=https", "--connect-timeout", "15", "--max-time", "45", LATEST,
        timeout=50,
    )
    response = re.split(r"\r?\n\r?\n", headers.strip())[-1].splitlines()
    if not response or not re.fullmatch(r"HTTP/[\d.]+ 302(?: .*)?", response[0].strip()):
        raise InstallError("GitHub releases/latest 未返回 HTTP 302")
    location = next(
        (line.split(":", 1)[1].strip() for line in response[1:] if line.lower().startswith("location:")),
        "",
    )
    tag_url = urlsplit(urljoin(LATEST, location))
    match = re.fullmatch(r"/jub0t/Concat/releases/tag/v(\d+\.\d+\.\d+)", tag_url.path, re.I)
    if tag_url.scheme != "https" or tag_url.netloc.lower() != "github.com" or not match:
        raise InstallError("GitHub releases/latest 返回了意外的发布地址")
    return match[1]


def download(url: str, destination: Path, maximum_bytes: int) -> None:
    command(
        "/usr/bin/curl", "-q", "--silent", "--show-error", "--fail", "--location",
        "--proto", "=https", "--proto-redir", "=https", "--max-redirs", "4",
        "--connect-timeout", "15", "--max-time", "600", "--retry", "2",
        "--retry-max-time", "610", "--max-filesize", str(maximum_bytes), "--output",
        destination, url, timeout=630,
    )


def expected_hash(checksums: Path, filename: str) -> str:
    matches = [
        match[1].lower()
        for line in checksums.read_text(encoding="utf-8").splitlines()
        if (match := CHECKSUM_LINE.fullmatch(line)) and match[2] == filename
    ]
    if len(matches) != 1:
        raise InstallError(f"SHA256SUMS 必须包含一条 {filename} 的校验记录")
    return matches[0]


def install_bundle(source: Path, version: str) -> tuple[Path, Path | None]:
    blocked = []
    for directory in application_directories():
        app = directory / "Concat.app"
        previous_version = bundle_version(app)
        if app.is_symlink() or (app.exists() and not previous_version):
            blocked.append(f"安装目标已存在且不能替换：{app}")
            continue
        try:
            directory.mkdir(parents=True, exist_ok=True)
            stage = Path(tempfile.mkdtemp(prefix=".concat-install-", dir=directory))
        except PermissionError:
            blocked.append(f"安装目录不可写：{directory}")
            continue
        staged_app = stage / "Concat.app"
        backup = None
        try:
            command("/usr/bin/ditto", source, staged_app)
            if bundle_version(staged_app) != version:
                raise InstallError(f"Concat.app 内的版本与发布标签 v{version} 不一致")
            command("/usr/bin/xattr", "-dr", "com.apple.quarantine", staged_app)
            if previous_version:
                rollback = Path(tempfile.mkdtemp(prefix=f".concat-rollback-{previous_version}-", dir=directory))
                backup = rollback / "Concat.app"
                app.rename(backup)
            staged_app.rename(app)
        except PermissionError:
            if backup and backup.exists():
                restore_bundle(backup, app)
            blocked.append(f"应用无法写入：{app}")
            continue
        except BaseException:
            if backup and backup.exists():
                restore_bundle(backup, app)
            raise
        else:
            return app, backup
        finally:
            shutil.rmtree(stage)
            if backup and not backup.exists():
                backup.parent.rmdir()
    raise InstallError("；".join(blocked))


def restore_bundle(backup: Path, destination: Path) -> None:
    try:
        backup.rename(destination)
    except OSError as exc:
        raise InstallError(f"未能恢复原有 Concat，原应用保存在 {backup}") from exc


def _install() -> dict:
    version = latest_version()
    installed = describe_concat()
    installed_version = installed["version"]
    if installed_version and version_key(installed_version) >= version_key(version):
        return {**installed, "changed": False, "release_tag": f"v{version}"}

    filename = f"Concat-{version}-macos-arm64.dmg"
    release = f"{REPOSITORY}/releases/download/v{version}"
    with tempfile.TemporaryDirectory(prefix="concat-release-", dir="/private/tmp") as scratch:
        work = Path(scratch)
        checksums = work / "SHA256SUMS"
        dmg = work / filename
        volume = work / "mounted"
        volume.mkdir()
        download(f"{release}/SHA256SUMS", checksums, 1024 * 1024)
        expected = expected_hash(checksums, filename)
        download(f"{release}/{filename}", dmg, 1024 * 1024 * 1024)
        digest = hashlib.sha256()
        with dmg.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        actual = digest.hexdigest()
        if actual != expected:
            raise InstallError(f"{filename} SHA-256 不匹配（期望 {expected}，实际 {actual}）")
        command("/usr/bin/hdiutil", "attach", "-nobrowse", "-readonly", "-mountpoint", volume, dmg)
        try:
            source = volume / "Concat.app"
            if source.is_symlink() or bundle_version(source) != version:
                raise InstallError("镜像中的 Concat.app 不完整，或与发布版本不匹配")
            destination, rollback = install_bundle(source, version)
        finally:
            try:
                command("/usr/bin/hdiutil", "detach", volume, timeout=30)
            except InstallError:
                command("/usr/bin/hdiutil", "detach", "-force", volume, timeout=30)
    result = {
        "installed": True,
        "changed": True,
        "version": version,
        "release_tag": f"v{version}",
        "app_path": str(destination),
        "sha256": actual,
    }
    if rollback:
        result["rollback_path"] = str(rollback)
    return result


def install_concat(data_dir: Path | None = None) -> dict:
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        raise InstallError("Concat 安装器需要 Apple Silicon macOS")
    lock_path = (Path(data_dir) if data_dir is not None else default_data_dir()) / ".concat-install.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        return _install()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--status", action="store_true", help="查看本机版本与路径")
    args = parser.parse_args()
    try:
        result = describe_concat() if args.status else install_concat()
    except (InstallError, OSError, subprocess.TimeoutExpired, ValueError) as exc:
        print(f"Concat: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
