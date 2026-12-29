"""Create and verify bounded media-library archives without secrets."""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
import zipfile
from pathlib import Path, PurePosixPath

from .path_safety import safe_file
from .paths import DATA_DIR


BACKUP_FORMAT = "yunyu-media-backup"
BACKUP_VERSION = 1
DEFAULT_KEEP = 3
MAX_FILES = 200_000
MAX_ARCHIVE_BYTES = 12 * 1024**3
MAX_MANIFEST_BYTES = 32 * 1024**2


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _backup_root(library_root: Path) -> Path:
    configured = str(os.getenv("YUNYU_BACKUP_DIR", "") or "").strip()
    root = Path(configured) if configured else DATA_DIR / "media_backups"
    root.mkdir(parents=True, exist_ok=True)
    try:
        root.resolve(strict=False).relative_to(Path(library_root).resolve(strict=False))
    except ValueError:
        return root
    raise ValueError("备份目录不能位于被备份的素材库内部。")


def create_media_backup(library_root: Path, *, label: str = "manual", scope: str = "") -> dict:
    library = Path(library_root).resolve(strict=True)
    backup_root = _backup_root(library)
    timestamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    safe_label = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff_-]+", "_", str(label or "manual"))[:40] or "manual"
    scope_token = re.sub(r"[^0-9A-Za-z_-]+", "", str(scope or "default"))[:36] or "default"
    archive = backup_root / f"media-{scope_token}-{timestamp}-{safe_label}.zip"
    temporary = backup_root / f".{archive.name}.{os.getpid()}.tmp"
    manifest: list[dict] = []
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as bundle:
            total_bytes = 0
            for path in sorted(library.rglob("*")):
                if not path.is_file():
                    continue
                resolved = path.resolve()
                try:
                    relative = resolved.relative_to(library).as_posix()
                except ValueError:
                    continue
                if relative.startswith(".media-backups/"):
                    continue
                if len(manifest) >= MAX_FILES:
                    break
                size = resolved.stat().st_size
                if size <= 0:
                    continue
                total_bytes += size
                if total_bytes > MAX_ARCHIVE_BYTES:
                    raise ValueError("媒体库超过单个备份包上限，请分批整理素材。")
                digest = _sha256(resolved)
                bundle.write(resolved, relative)
                manifest.append({"path": relative, "bytes": size, "sha256": digest})
            bundle.writestr(
                "media-backup-manifest.json",
                json.dumps(
                    {
                        "format": BACKUP_FORMAT,
                        "version": BACKUP_VERSION,
                        "created_at": timestamp,
                        "scope": str(scope or "")[:120],
                        "file_count": len(manifest),
                        "files": manifest,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
            )
        os.replace(temporary, archive)
    finally:
        temporary.unlink(missing_ok=True)
    result = {
        "ok": True,
        "archive": archive.name,
        "path": str(archive),
        "bytes": archive.stat().st_size,
        "file_count": len(manifest),
        "sha256": _sha256(archive),
        "created_at": timestamp,
        "scope": str(scope or "")[:120],
    }
    archive.with_suffix(".json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def verify_media_backup(library_root: Path, archive_name: str, *, scope: str = "") -> dict:
    library = Path(library_root).resolve(strict=True)
    backup_root = _backup_root(library)
    archive = safe_file(backup_root / Path(archive_name).name, backup_root, {".zip"})
    if not archive:
        raise ValueError("备份包不存在。")
    try:
        with zipfile.ZipFile(archive) as bundle:
            info = bundle.getinfo("media-backup-manifest.json")
            if info.file_size > MAX_MANIFEST_BYTES:
                raise ValueError("备份清单过大。")
            manifest = json.loads(bundle.read("media-backup-manifest.json").decode("utf-8"))
            if not isinstance(manifest, dict) or manifest.get("format") != BACKUP_FORMAT:
                raise ValueError("不是云屿媒体备份包。")
            recorded_scope = str(manifest.get("scope") or "")
            # Legacy backups without a scope can no longer be inspected,
            # verified, restored, or downloaded through a project endpoint.
            # Their location alone is not proof of ownership.
            if scope and recorded_scope != str(scope):
                raise ValueError("备份包不属于当前项目或运营账号。")
            files = [item for item in manifest.get("files", []) if isinstance(item, dict)]
            invalid = []
            for item in files:
                relative = str(item.get("path") or "")
                pure = PurePosixPath(relative)
                if not relative or pure.is_absolute() or ".." in pure.parts or "\\" in relative:
                    invalid.append(relative)
                    continue
                try:
                    entry = bundle.getinfo(relative)
                except KeyError:
                    invalid.append(relative)
                    continue
                if entry.file_size != int(item.get("bytes") or -1):
                    invalid.append(relative)
                    continue
                digest = hashlib.sha256()
                with bundle.open(relative) as stream:
                    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                        digest.update(chunk)
                if digest.hexdigest() != str(item.get("sha256") or "").lower():
                    invalid.append(relative)
            declared_names = {str(item.get("path") or "") for item in files}
            actual_names = {name for name in bundle.namelist() if name != "media-backup-manifest.json"}
            unexpected = sorted(actual_names - declared_names)
            if int(manifest.get("file_count") if manifest.get("file_count") is not None else -1) != len(files):
                invalid.append("file_count")
            if unexpected:
                invalid.extend(unexpected[:20])
            return {
                "ok": not invalid,
                "archive": archive.name,
                "bytes": archive.stat().st_size,
                "file_count": len(files),
                "invalid": invalid[:20],
                "verified_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            }
    except zipfile.BadZipFile as exc:
        raise ValueError("备份包已损坏。") from exc


def list_media_backups(library_root: Path, limit: int = 20, *, scope: str = "") -> dict:
    library = Path(library_root).resolve(strict=True)
    backup_root = _backup_root(library)
    rows = []
    for path in sorted(backup_root.glob("media-*.zip"), key=lambda item: item.stat().st_mtime, reverse=True):
        try:
            row = {
                "name": path.name,
                "bytes": path.stat().st_size,
                "created_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(path.stat().st_mtime)),
            }
            sidecar = path.with_suffix(".json")
            if sidecar.is_file():
                extra = json.loads(sidecar.read_text(encoding="utf-8"))
                if isinstance(extra, dict):
                    row.update({key: extra.get(key) for key in ("file_count", "sha256", "created_at") if extra.get(key) is not None})
            if scope and str(row.get("scope") or "") != str(scope):
                continue
            rows.append(row)
        except Exception:
            continue
        if len(rows) >= max(1, min(100, int(limit))):
            break
    return {"root": str(backup_root), "items": rows}


def prune_media_backups(library_root: Path, keep: int = DEFAULT_KEEP) -> dict:
    library = Path(library_root).resolve(strict=True)
    backup_root = _backup_root(library)
    paths = sorted(backup_root.glob("media-*.zip"), key=lambda item: item.stat().st_mtime, reverse=True)
    keep_count = max(1, min(50, int(keep)))
    removed = []
    for path in paths[keep_count:]:
        path.unlink(missing_ok=True)
        path.with_suffix(".json").unlink(missing_ok=True)
        removed.append(path.name)
    return {"ok": True, "removed": removed, "kept": min(len(paths), keep_count)}

def restore_media_backup(library_root: Path, archive_name: str, *, scope: str = "") -> dict:
    """Restore files without deleting newer library content.

    A fresh safety backup is created before extraction. Archive paths are
    revalidated and each file is written atomically below the project media root.
    """
    library = Path(library_root).resolve(strict=True)
    verification = verify_media_backup(library, archive_name, scope=scope)
    if not verification.get("ok"):
        raise ValueError("备份包校验失败，已拒绝恢复。")
    create_media_backup(library, label="before-restore", scope=scope)
    backup_root = _backup_root(library)
    archive = safe_file(backup_root / Path(archive_name).name, backup_root, {".zip"})
    restored = []
    with zipfile.ZipFile(archive) as bundle:
        manifest = json.loads(bundle.read("media-backup-manifest.json").decode("utf-8"))
        for item in manifest.get("files", []):
            relative = str(item.get("path") or "")
            pure = PurePosixPath(relative)
            if not relative or pure.is_absolute() or ".." in pure.parts:
                continue
            target = (library / Path(*pure.parts)).resolve(strict=False)
            try:
                target.relative_to(library)
            except ValueError:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_name(f".{target.name}.{os.getpid()}.restore")
            try:
                with bundle.open(relative) as source, temporary.open("wb") as output:
                    while True:
                        chunk = source.read(1024 * 1024)
                        if not chunk:
                            break
                        output.write(chunk)
                os.replace(temporary, target)
                restored.append(relative)
            finally:
                temporary.unlink(missing_ok=True)
    return {"ok": True, "archive": archive.name, "restored": len(restored), "files": restored[:200]}
