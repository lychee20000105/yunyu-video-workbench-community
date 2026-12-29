"""Explicit, integrity-checked backups for the single-server data store.

Backups are data snapshots only; media libraries are intentionally excluded.
Restore always targets a new directory unless the caller explicitly opts in to
replacing an existing empty/current data directory.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from .paths import DATA_DIR, ROOT, VOICE_DIR


BACKUP_VERSION = 1


def backup_root() -> Path:
    configured = os.getenv("YUNYU_BACKUP_DIR", "").strip()
    return Path(configured) if configured else ROOT / "backups"


def _source_roots() -> list[tuple[str, Path]]:
    roots = [("data", DATA_DIR)]
    # Keep data configured outside the repository in the snapshot as well.
    for key in (
        "YUNYU_CREDITS_PATH",
        "YUNYU_PROJECTS_PATH",
        "YUNYU_USERS_PATH",
        "YUNYU_SETTINGS_PATH",
        "YUNYU_REVOKED_SESSIONS_PATH",
        "YUNYU_AGENT_DB_PATH",
        "YUNYU_PUBLISHING_DB_PATH",
    ):
        value = os.getenv(key, "").strip()
        if not value:
            continue
        path = Path(value)
        if not path.is_relative_to(DATA_DIR):
            roots.append((f"overrides/{key.lower()}", path))
    return roots


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def create_backup(destination: Path | None = None) -> Path:
    """Create an atomic zip snapshot and return its path."""
    target_dir = Path(destination) if destination else backup_root()
    target_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    output = target_dir / f"yunyu-data-{timestamp}-{uuid4().hex[:8]}.zip"
    temporary = target_dir / f".{output.name}.tmp"
    manifest: dict[str, dict[str, str | int]] = {}
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            for label, source in _source_roots():
                if source.is_file():
                    files = [(source, Path(label) / source.name)]
                elif source.is_dir():
                    files = [(path, Path(label) / path.relative_to(source)) for path in source.rglob("*") if path.is_file()]
                else:
                    continue
                for path, archive_name in files:
                    if path.is_symlink():
                        continue
                    name = archive_name.as_posix()
                    archive.write(path, name)
                    manifest[name] = {"sha256": _sha256(path), "bytes": path.stat().st_size}
            archive.writestr(
                "manifest.json",
                json.dumps(
                    {
                        "version": BACKUP_VERSION,
                        "created_at": datetime.now(timezone.utc).isoformat(),
                        "files": manifest,
                        "media_excluded": True,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
            )
        os.replace(temporary, output)
        return output
    finally:
        temporary.unlink(missing_ok=True)


def verify_backup(archive_path: Path) -> dict:
    archive_path = Path(archive_path)
    with zipfile.ZipFile(archive_path) as archive:
        manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
        files = manifest.get("files", {})
        for name, info in files.items():
            if not _safe_archive_name(name):
                raise ValueError(f"备份包含不安全路径：{name}")
            content = archive.read(name)
            if hashlib.sha256(content).hexdigest() != str(info.get("sha256")):
                raise ValueError(f"备份校验失败：{name}")
            if len(content) != int(info.get("bytes", -1)):
                raise ValueError(f"备份大小校验失败：{name}")
    return manifest


def restore_backup(archive_path: Path, target: Path, *, overwrite: bool = False) -> Path:
    """Restore into *target* after explicit validation; never silently overwrite."""
    archive_path = Path(archive_path).resolve()
    target = Path(target).resolve()
    if not archive_path.is_file():
        raise FileNotFoundError(archive_path)
    if target.exists() and not overwrite:
        raise FileExistsError("恢复目标已存在。请指定新的暂存目录，或明确传入 overwrite=True。")
    target.parent.mkdir(parents=True, exist_ok=True)
    verify_backup(archive_path)
    staging = Path(tempfile.mkdtemp(prefix="yunyu-restore-", dir=str(target.parent)))
    try:
        with zipfile.ZipFile(archive_path) as archive:
            for member in archive.infolist():
                name = member.filename
                if name == "manifest.json":
                    continue
                if not _safe_archive_name(name):
                    raise ValueError(f"备份包含不安全路径：{name}")
                destination = (staging / name).resolve()
                if not destination.is_relative_to(staging):
                    raise ValueError(f"备份路径越界：{name}")
                destination.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(member) as source, destination.open("xb") as output:
                    shutil.copyfileobj(source, output)
        if overwrite:
            # Replace only after complete extraction and verification.
            old = target.with_name(target.name + ".before-restore")
            shutil.rmtree(old, ignore_errors=True)
            if target.exists():
                shutil.move(str(target), str(old))
            shutil.move(str(staging), str(target))
            shutil.rmtree(old, ignore_errors=True)
        else:
            shutil.move(str(staging), str(target))
        return target
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _safe_archive_name(name: str) -> bool:
    path = Path(name)
    return bool(name) and not path.is_absolute() and ".." not in path.parts and "\\" not in name
