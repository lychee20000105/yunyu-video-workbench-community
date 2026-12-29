"""Incremental, read-only indexing of user media and derived cover art."""

from __future__ import annotations

import base64
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from fractions import Fraction
import hashlib
import itertools
import json
import math
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
from threading import Lock
from typing import Any, BinaryIO
import unicodedata
from uuid import uuid4

import numpy as np
from PIL import Image, ImageOps
import requests

from .config import SettingsStore, atomic_writer, managed_directory, save_upload, upload_filename, validate_base_url, validate_root
from .db import Database
from .models import LocalModels, description_prompt, parse_description
from .processes import media_binary, tool_environment
from .taxonomy import domain_for, infer_image_role, match_tags


VIDEO_EXTENSIONS = frozenset({".mp4", ".mov", ".m4v", ".mts"})
IMAGE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"})
HEIF_EXTENSIONS = frozenset({".heic", ".heif"})
MEDIA_EXTENSIONS = VIDEO_EXTENSIONS | IMAGE_EXTENSIONS
IGNORED_DIRS = frozenset({
    "@eaDir", "#recycle", ".Trashes", ".Spotlight-V100", ".fseventsd",
    "_待清理回收站", "THMBNL", "SUB", "__MACOSX",
})
_IGNORED_DIRECTORY_NAMES = frozenset(name.casefold() for name in IGNORED_DIRS)
_IGNORED_FILE_EXTENSIONS = frozenset({".lrv", ".thm"})
COVER_SIZE = 576
GRID_CELL_SIZE = 320
SEMANTIC_BATCH = 256

CLIP_SELECT = """
SELECT c.*, f.contains_minor AS file_minor, f.event_id AS file_event_id,
       f.publish_consent AS file_publish_consent, f.minor_guardian_consent AS file_guardian_consent,
       f.redacted_asset_hash AS file_redacted_asset_hash, f.root_id, f.path AS relative_path, f.event, f.media_type, f.size,
       f.mtime_ns, f.duration, f.width, f.height, f.fps, f.shot_at, f.online, f.video_metadata_json,
       f.fingerprint, f.content_hash, f.manual_hidden, f.reusable, r.path AS root_path, r.enabled, r.detached
FROM clips c JOIN files f ON f.id = c.file_id JOIN roots r ON r.id = f.root_id
"""


def content_hash(source: Path) -> str:
    with source.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def directory_clause(relative: str, recursive: bool):
    if relative and (relative.startswith("/") or any(part in ("", ".", "..") for part in relative.split("/"))):
        raise ValueError("子目录路径无效")
    prefix = relative + "/" if relative else ""
    condition = "substr(f.path,1,length(?))=?"
    parameters = [prefix, prefix]
    if not recursive:
        condition += " AND instr(substr(f.path,length(?)+1),'/')=0"
        parameters.append(prefix)
    return condition, parameters


def _no_op(*args: object) -> None:
    pass


def _identifier(*values: object) -> str:
    material = "\0".join(str(value) for value in values).encode("utf-8")
    return hashlib.blake2b(material, digest_size=16).hexdigest()


def ignored_directory(name: str) -> bool:
    return name.casefold() in _IGNORED_DIRECTORY_NAMES


def ignored_file(name: str) -> bool:
    return name.startswith(".") or Path(name).suffix.casefold() in _IGNORED_FILE_EXTENSIONS


def _ancestor_paths(relative: str) -> Iterator[str]:
    while "/" in relative:
        relative = relative.rsplit("/", 1)[0]
        yield relative


def _root_rule(row: sqlite3.Row) -> dict:
    rule = dict(row)
    rule["tags"] = json.loads(rule.pop("tags_json"))
    return rule


def list_root_rules(conn: sqlite3.Connection, root_id: str) -> dict[str, dict]:
    return {
        row["rel_path"]: _root_rule(row)
        for row in conn.execute("SELECT * FROM root_rules WHERE root_id=?", (root_id,))
    }


class _ScanRules:
    def __init__(self, root: dict, rules: dict[str, dict]):
        self.rules = rules
        self.unmatched_policy = root["unmatched_policy"]
        self.default_domain = root["default_domain"]
        self.default_tags = tuple(json.loads(root["default_tags_json"]))

    def applicable(self, relative: str, entry_type: str) -> Iterator[dict]:
        exact = self.rules.get(relative)
        if exact is not None and exact["entry_type"] == entry_type:
            yield exact
        for parent in _ancestor_paths(relative):
            rule = self.rules.get(parent)
            if rule is not None and rule["entry_type"] == "dir":
                yield rule

    def action(self, relative: str, entry_type: str) -> str:
        nearest = next(self.applicable(relative, entry_type), None)
        if nearest is not None:
            return nearest["action"]
        return self.unmatched_policy if entry_type == "dir" or "/" in relative else "include"

    def assignment(self, relative: str, entry_type: str = "file") -> tuple[str | None, tuple[str, ...]]:
        rules = tuple(self.applicable(relative, entry_type))
        domain = next((rule["domain_group"] for rule in rules if rule["domain_group"]), self.default_domain)
        tags = next((tuple(rule["tags"]) for rule in rules if rule["tags"]), self.default_tags)
        return domain, tags


def _custom_domain_labels(conn: sqlite3.Connection) -> dict[str, str]:
    return {row["id"]: row["label"] for row in conn.execute("SELECT id,label FROM custom_domains")}


def _assignment_tags(domain: str | None, tags: tuple[str, ...], labels: dict[str, str]) -> tuple[str, ...]:
    label = labels.get(domain) if domain is not None else None
    return tuple(dict.fromkeys((*tags, label))) if label else tags


def _media_command(*args: str | Path, cwd: Path | None = None, timeout: float = 90) -> str:
    result = subprocess.run(
        [media_binary(str(args[0])), *map(str, args[1:])], env=tool_environment(), cwd=cwd, stdin=subprocess.DEVNULL,
        capture_output=True, text=True, errors="replace", timeout=timeout,
    )
    if result.returncode:
        details = result.stderr.strip() or result.stdout.strip()
        raise RuntimeError(f"{Path(args[0]).name} 退出码 {result.returncode}：{details[-4000:]}")
    return result.stdout


def _directory_available(path: Path) -> bool:
    try:
        return path.resolve(strict=True) == path and path.is_dir()
    except (OSError, RuntimeError):
        return False


def find_mounted_root(conn: sqlite3.Connection, directory: Path) -> sqlite3.Row | None:
    """Locate an existing mount, even when its case or Unicode spelling differs."""
    root = conn.execute("SELECT * FROM roots WHERE path=?", (str(directory),)).fetchone()
    if root is not None:
        return root
    spelling = unicodedata.normalize("NFD", str(directory)).casefold()
    for candidate in conn.execute("SELECT * FROM roots ORDER BY id"):
        if unicodedata.normalize("NFD", candidate["path"]).casefold() != spelling:
            continue
        stored = Path(candidate["path"])
        try:
            if _directory_available(stored) and stored.samefile(directory):
                return candidate
        except OSError:
            continue
    return None


@contextmanager
def mount_transaction(db: Database, directory: Path):
    """Resolve aliases before taking a write lock, then recheck the mount list."""
    from .db import Conflict

    def identities(conn):
        return [(r["id"], r["path"]) for r in conn.execute("SELECT id,path FROM roots ORDER BY id")]

    with db.connect() as conn:
        before = identities(conn)
        existing = find_mounted_root(conn, directory)
    with db.connect(write=True) as conn:
        if identities(conn) != before:
            raise Conflict("挂载目录已变化，请刷新重试")
        current = conn.execute("SELECT * FROM roots WHERE id=?", (existing["id"],)).fetchone() if existing else None
        yield conn, current


def _positive_number(value: Any) -> float | None:
    try:
        result = float(Fraction(str(value)))
    except (TypeError, ValueError, ZeroDivisionError, OverflowError):
        return None
    return result if math.isfinite(result) and result > 0 else None


def _start_time(stream: dict) -> float:
    try:
        value = float(stream.get("start_time", ""))
        if math.isfinite(value):
            return value
    except (TypeError, ValueError):
        pass
    try:
        return float(Fraction(stream["time_base"]) * int(stream["start_pts"]))
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return 0.0


def _video_metadata(source: Path) -> dict[str, Any]:
    details = json.loads(_media_command(
        "ffprobe", "-v", "error", "-protocol_whitelist", "file,pipe",
        "-show_streams", "-show_format", "-of", "json", source,
    ))
    stream = next(
        (stream for stream in details.get("streams", []) if stream.get("codec_type") == "video" and not stream.get("disposition", {}).get("attached_pic")),
        None,
    )
    if stream is None:
        raise ValueError("素材没有可用的视频轨")
    format_details = details.get("format", {})
    duration = _positive_number(stream.get("duration")) or _positive_number(format_details.get("duration"))
    if duration is None:
        raise ValueError("无法确定视频时长")
    width, height = int(stream["width"]), int(stream["height"])
    stream_tags = stream.get("tags", {})
    rotation = next(
        (side["rotation"] for side in stream.get("side_data_list", []) if "rotation" in side),
        stream_tags.get("rotate", 0),
    )
    if abs(float(rotation)) % 180 == 90:
        width, height = height, width
    avg = _positive_number(stream.get("avg_frame_rate")) or 0.0
    rate = _positive_number(stream.get("r_frame_rate")) or 0.0
    transfer = stream.get("color_transfer") or ""
    start = _start_time(stream)
    audio = []
    for item in details.get("streams", []):
        if item["codec_type"] == "audio":
            audio.append({
                "index": int(item["index"]), "audio_stream_index": len(audio),
                "codec": item.get("codec_name", ""), "channels": int(item.get("channels") or 0),
                "sample_rate": int(item.get("sample_rate") or 0), "start_pts_sec": _start_time(item),
                "av_offset_sec": _start_time(item) - start, "duration": _positive_number(item.get("duration")),
            })
    return {
        "duration": duration,
        "audio_streams": audio,
        "avg_fps": avg, "r_fps": rate,
        "is_vfr": bool(avg and rate and not math.isclose(avg, rate, rel_tol=0.001)),
        "start_pts_sec": start, "video_delay": max(0, start - _start_time(format_details)),
        "color_transfer": transfer, "is_hdr": transfer in ("arib-std-b67", "smpte2084"),
        "width": width,
        "height": height,
        "fps": avg or rate,
        "shot_at": stream_tags.get("creation_time") or format_details.get("tags", {}).get("creation_time"),
        "stream_index": int(stream["index"]),
    }


_VIDEO_FIELDS = ("avg_fps", "r_fps", "is_vfr", "start_pts_sec", "color_transfer", "is_hdr", "audio_streams")


def _video_fields_json(metadata: dict) -> str:
    return json.dumps({key: metadata[key] for key in _VIDEO_FIELDS if key in metadata}, separators=(",", ":"))


def _windows(duration: float) -> Iterator[tuple[float, float]]:
    if duration <= 15:
        yield 0.0, duration
        return
    for start in range(0, math.ceil(duration), 6):
        yield float(start), min(float(start + 6), duration)


@contextmanager
def _atomic_jpeg(path: Path) -> Iterator[Path]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with atomic_writer(path, prefix=".image-", suffix=".jpg") as temporary:
        yield Path(temporary.name)


def _image_for_processing(source: Path, cache: Path) -> Path:
    if source.suffix.casefold() not in HEIF_EXTENSIONS:
        return source
    converted = cache / "image.jpg"
    if not converted.is_file():
        with _atomic_jpeg(converted) as temporary:
            _media_command("/usr/bin/sips", "-s", "format", "jpeg", "-s", "formatOptions", "best", source, "--out", temporary)
    return converted


def _photo_cover(source: Path, cover: Path) -> dict[str, Any]:
    with Image.open(source) as image:
        exif = image.getexif()
        date = exif.get(306)
        if 34665 in exif:
            date = exif.get_ifd(34665).get(36867) or date
        upright = ImageOps.exif_transpose(image)
        width, height = upright.size
        if not cover.is_file():
            upright.thumbnail((COVER_SIZE, COVER_SIZE), Image.Resampling.LANCZOS)
            with _atomic_jpeg(cover) as temporary:
                upright.convert("RGB").save(temporary, quality=88)
    if date:
        try:
            date = datetime.strptime(date, "%Y:%m:%d %H:%M:%S").isoformat()
        except (TypeError, ValueError):
            date = None
    return {"width": width, "height": height, "fps": 0.0, "duration": 0.0, "shot_at": date}


def _video_covers(source: Path, *, cover: Path, grid: Path, start: float, end: float, stream_index: int) -> None:
    if cover.is_file() and grid.is_file():
        return
    cover.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="frames-", dir=cover.parent) as scratch:
        work = Path(scratch)
        spacing = max((end - start) / 4, 0.0001)
        try:
            _media_command(
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                "-protocol_whitelist", "file,pipe", "-ss", f"{start:.8f}", "-i", source,
                "-map", f"0:{stream_index}", "-t", f"{end - start:.8f}",
                "-vf", f"fps=fps={1 / spacing:.9f}:start_time=0:round=up,scale={COVER_SIZE}:{COVER_SIZE}:force_original_aspect_ratio=decrease",
                "-an", "-sn", "-frames:v", "4", "-q:v", "3", "frame-%02d.jpg", cwd=work,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("FFmpeg 视频宫格取帧超时") from exc
        frames = list(sorted(work.glob("frame-*.jpg")))
        if not frames:
            # A clip shorter than a source frame still has a valid cover if FFmpeg can
            # decode at that timestamp. Seeking back avoids rounding past the last frame.
            _media_command(
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                "-protocol_whitelist", "file,pipe", "-ss", f"{max(0, start - 0.04):.8f}", "-i", source,
                "-map", f"0:{stream_index}", "-vf",
                f"scale={COVER_SIZE}:{COVER_SIZE}:force_original_aspect_ratio=decrease",
                "-an", "-sn", "-frames:v", "1", "-q:v", "3", "frame-01.jpg", cwd=work,
            )
            frames = list(work.glob("frame-*.jpg"))
        if not frames:
            raise ValueError("FFmpeg 未解码出任何视频画面")
        with Image.open(frames[len(frames) // 2]) as chosen:
            with _atomic_jpeg(cover) as temporary:
                chosen.convert("RGB").save(temporary, quality=88)
        with Image.open(frames[0]) as first:
            cell_width, cell_height = ImageOps.contain(first, (GRID_CELL_SIZE, GRID_CELL_SIZE)).size
        collage = Image.new("RGB", (2 * cell_width, 2 * cell_height), "#191919")
        for index in range(4):
            with Image.open(frames[min(index, len(frames) - 1)]) as frame:
                fitted = ImageOps.pad(frame.convert("RGB"), (cell_width, cell_height), color="#191919")
                collage.paste(fitted, (index % 2 * cell_width, index // 2 * cell_height))
        with _atomic_jpeg(grid) as temporary:
            collage.save(temporary, quality=88)


class AssetLibrary:
    """Original assets remain on their mounted disks. Only derivatives enter data/."""

    def __init__(self, db: Database, settings: SettingsStore | None = None, models: LocalModels | None = None):
        self.db = db
        self.settings = settings if settings is not None else SettingsStore(db.data_dir)
        self.models = models if models is not None else LocalModels(db.model_dir, settings_dir=db.data_dir)
        self.cache_dir = db.data_dir / "media_cache"
        self._scan_lock = Lock()

    def _root(self, root_id: str) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM roots WHERE id = ?", (root_id,)).fetchone()
        return dict(row) if row is not None else None

    @staticmethod
    def _public_root(root: dict[str, Any], rules: dict[str, dict] | None = None) -> dict[str, Any]:
        directory = Path(root["path"])
        online = _directory_available(directory)
        dir_rules = {path: rule for path, rule in (rules or {}).items() if rule["entry_type"] == "dir"}
        policy = root.get("unmatched_policy", "include")
        pending = sum(rule["action"] == "pending" for rule in dir_rules.values())
        if online and policy == "pending":
            try:
                with os.scandir(directory) as entries:
                    for entry in entries:
                        if entry.name not in dir_rules and not ignored_directory(entry.name) and entry.is_dir(follow_symlinks=False):
                            pending += 1
            except OSError:
                pass
        return {
            **{key: value for key, value in root.items() if key != "default_tags_json"},
            "enabled": bool(root["enabled"]), "allow_api": bool(root["allow_api"]), "online": online,
            "default_domain": root.get("default_domain"), "default_tags": json.loads(root.get("default_tags_json", "[]")),
            "unmatched_policy": policy, "pending_count": pending,
        }

    def list_roots(self) -> list[dict[str, Any]]:
        with self.db.connect() as conn:
            roots = conn.execute("SELECT * FROM roots WHERE NOT detached ORDER BY label COLLATE NOCASE, id").fetchall()
            rules_by_root = defaultdict(dict)
            for row in conn.execute("SELECT root_id,rel_path,entry_type,action FROM root_rules WHERE entry_type='dir'"):
                rules_by_root[row["root_id"]][row["rel_path"]] = row
        return [self._public_root(dict(row), rules_by_root[row["id"]]) for row in roots]

    def add_root(self, path: Path | str, label: str | None = None, *, enabled: bool = True, allow_api: bool = False) -> dict[str, Any]:
        directory = validate_root(path, self.db.data_dir)
        from .workspaces import reserve_root
        reserve_root(self.db, directory)
        root = {
            "id": _identifier("root", directory), "path": str(directory),
            "label": (label or "").strip() or directory.name, "enabled": enabled, "allow_api": allow_api,
        }
        rules = {}
        try:
            with mount_transaction(self.db, directory) as (conn, existing):
                if existing and existing["detached"]:
                    row = conn.execute("""UPDATE roots SET detached=0, enabled=?, allow_api=?, label=COALESCE(?,label)
                                          WHERE id=? RETURNING *""",
                                       (enabled, allow_api, label, existing["id"])).fetchone()
                    root = dict(row)
                    rules = list_root_rules(conn, row["id"])
                elif existing is not None:
                    raise ValueError(f"素材目录已挂载：{directory}")
                else:
                    conn.execute(
                        "INSERT INTO roots (id, path, label, enabled, allow_api) VALUES (:id, :path, :label, :enabled, :allow_api)",
                        root,
                    )
        except sqlite3.IntegrityError as exc:
            raise ValueError(f"素材目录已挂载：{directory}") from exc
        return self._public_root(root, rules)

    def edit_root(self, root_id: str, *, label: str | None = None, enabled: bool | None = None, allow_api: bool | None = None) -> dict[str, Any]:
        with self.db.connect(write=True) as conn:
            row = conn.execute("SELECT * FROM roots WHERE id = ?", (root_id,)).fetchone()
            if row is None:
                raise KeyError(root_id)
            root = dict(row)
            if label is not None:
                root["label"] = label.strip() or Path(root["path"]).name
            if enabled is not None:
                root["enabled"] = enabled
            if allow_api is not None:
                root["allow_api"] = allow_api
            conn.execute("UPDATE roots SET label=:label, enabled=:enabled, allow_api=:allow_api WHERE id=:id AND NOT detached", root)
            rules = list_root_rules(conn, root_id)
        return self._public_root(root, rules)

    def delete_root(self, root_id: str) -> bool:
        with self.db.connect(write=True) as conn:
            return bool(conn.execute("UPDATE roots SET detached=1,enabled=0 WHERE id=? AND NOT detached", (root_id,)).rowcount)

    def purge_root(self, root_id: str) -> bool:
        from .db import Conflict
        with self.db.connect(write=True) as conn:
            refs = [row[0] for row in conn.execute("""
                SELECT DISTINCT p.title FROM project_clip_refs p JOIN clips c ON c.id=p.clip_id
                JOIN files f ON f.id=c.file_id WHERE f.root_id=?""", (root_id,))]
            if refs:
                raise Conflict("仍被以下工程引用：" + "、".join(refs))
            return bool(conn.execute("DELETE FROM roots WHERE id=? AND detached", (root_id,)).rowcount)

    def sync_root_rules(self, conn: sqlite3.Connection, root_id: str) -> None:
        """Apply stored rules to indexed files in the caller's write transaction."""
        root = conn.execute("SELECT * FROM roots WHERE id=?", (root_id,)).fetchone()
        if root is None:
            raise KeyError(root_id)
        rules = _ScanRules(dict(root), list_root_rules(conn, root_id))
        labels = _custom_domain_labels(conn)
        removals = []
        assignments = defaultdict(list)
        for file in conn.execute("SELECT id,path FROM files WHERE root_id=?", (root_id,)):
            if rules.action(file["path"], "file") != "include":
                removals.append(file["id"])
                continue
            domain, tags = rules.assignment(file["path"])
            if domain or tags:
                assignments[(domain, _assignment_tags(domain, tags, labels))].append(file["id"])
        conn.execute("UPDATE files SET hidden=0 WHERE root_id=? AND hidden", (root_id,))
        if removals:
            conn.execute("UPDATE files SET hidden=1 WHERE id IN (SELECT value FROM json_each(?))", (json.dumps(removals),))
        conn.execute("DELETE FROM rule_tags WHERE clip_id IN (SELECT c.id FROM clips c JOIN files f ON f.id=c.file_id WHERE f.root_id=?)", (root_id,))
        conn.execute("UPDATE clips SET rule_domain=NULL WHERE rule_domain IS NOT NULL AND file_id IN (SELECT id FROM files WHERE root_id=?)", (root_id,))
        for (domain, tags), ids in assignments.items():
            file_ids = json.dumps(ids)
            if domain:
                conn.execute("""UPDATE clips SET rule_domain=? WHERE domain_group_source!='user'
                                AND file_id IN (SELECT value FROM json_each(?))""", (domain, file_ids))
            if tags:
                conn.execute("""
                    INSERT INTO rule_tags(clip_id,tag)
                    SELECT c.id,t.value FROM clips c CROSS JOIN json_each(?) t
                    WHERE c.file_id IN (SELECT value FROM json_each(?))
                """, (json.dumps(tags, ensure_ascii=False), file_ids))

    def import_files(self, files: Iterable[tuple[str | None, BinaryIO]]) -> dict[str, Any]:
        uploads = [(upload_filename(name, MEDIA_EXTENSIONS), stream) for name, stream in files]
        if not uploads:
            raise ValueError("请选择要导入的素材。")
        with self._scan_lock:
            directory = managed_directory(self.db.data_dir, "imports", create=True)
            with self.db.connect(write=True) as conn:
                root = dict(conn.execute("""
                    INSERT INTO roots (id, path, label) VALUES (?, ?, '快捷导入收件箱')
                    ON CONFLICT(path) DO UPDATE SET enabled=1,detached=0 RETURNING *
                """, (_identifier("root", directory), str(directory))).fetchone())

            paths = []
            files_to_index = []
            rows = []
            try:
                for name, stream in uploads:
                    source = self._save_import(directory, root["id"], name, stream)
                    paths.append(source)
                    info = self._source_stat(source, directory)
                    file = self._file_metadata(root, source.name, _identifier(root["id"], source.name), info)
                    rows.append(file)
                    clips = self._analyze_file(file, source, info, [], _no_op)
                    files_to_index.append((file, clips))
                with self.db.connect(write=True) as conn:
                    if not self._write_files(conn, files_to_index, root):
                        raise ValueError("快捷导入收件箱已停用，请重试。")
                    imported = []
                    for file in rows:
                        clips = conn.execute(CLIP_SELECT + " WHERE f.id=? ORDER BY c.in_sec", (file["id"],)).fetchall()
                        tags = self._tags(conn, [clip["id"] for clip in clips])
                        imported.extend(self._public_clip(clip, tags[clip["id"]]) for clip in clips)
            except BaseException as error:
                for path in paths:
                    path.unlink(missing_ok=True)
                for file in rows:
                    cache = self._cache(file)
                    if cache.resolve() == cache:
                        shutil.rmtree(cache, ignore_errors=True)
                if isinstance(error, (OSError, subprocess.SubprocessError)):
                    raise ValueError("无法读取或保存上传的素材。") from error
                raise

            return {"root": self._public_root(root), "clips": imported}

    def _save_import(self, directory: Path, root_id: str, name: str, stream: BinaryIO) -> Path:
        original = Path(name)
        source = directory / original
        while True:
            with self.db.connect() as conn:
                indexed = conn.execute("SELECT 1 FROM files WHERE root_id=? AND path=?", (root_id, source.name)).fetchone()
            if indexed is None and not os.path.lexists(source):
                try:
                    save_upload(stream, source)
                    return source
                except FileExistsError:
                    stream.seek(0)
            source = directory / f"{original.stem[:48]}-{uuid4().hex[:12]}{original.suffix}"

    def scan(
        self,
        root_id: str | None = None,
        *,
        progress: Callable[[dict[str, Any]], None] = _no_op,
        checkpoint: Callable[[], None] = _no_op,
    ) -> dict[str, Any]:
        """Scan one or every enabled mount. Cancellations leave incomplete files retryable."""
        while not self._scan_lock.acquire(timeout=0.2):
            checkpoint()
        try:
            checkpoint()
            with self.db.connect() as conn:
                if root_id is None:
                    roots = conn.execute("SELECT * FROM roots WHERE NOT detached ORDER BY label COLLATE NOCASE, id").fetchall()
                else:
                    roots = conn.execute("SELECT * FROM roots WHERE id=?", (root_id,)).fetchall()
                    if not roots:
                        raise KeyError(root_id)
            summary = {"roots": 0, "scanned": 0, "unchanged": 0, "offline": 0, "clips": 0, "errors": []}
            for root in roots:
                checkpoint()
                if root["enabled"]:
                    summary["roots"] += 1
                    self._scan_root(dict(root), summary, progress, checkpoint)
            return summary
        finally:
            self._scan_lock.release()

    def _scan_root(self, root: dict[str, Any], summary: dict, progress: Callable, checkpoint: Callable) -> None:
        root_id = root["id"]
        with self.db.connect() as conn:
            current_root = conn.execute("SELECT * FROM roots WHERE id=?", (root_id,)).fetchone()
            if current_root is None or not current_root["enabled"]:
                return
            root = dict(current_root)
            directory = Path(root["path"])
            rules = _ScanRules(root, list_root_rules(conn, root_id))
            existing = {
                row["path"]: dict(row) for row in conn.execute("""
                    SELECT f.*, EXISTS (
                        SELECT 1 FROM clips c LEFT JOIN vectors v ON v.id=c.vec_row
                        WHERE c.file_id=f.id AND NOT c.retired AND (c.tag_source='metadata' OR v.id IS NULL OR v.space!=?)
                    ) AS needs_analysis FROM files f WHERE root_id=?
                """, (self.models.embedding_space, root_id))
            }
        include_ancestors = {
            parent for rule in rules.rules.values() if rule["action"] == "include"
            for parent in _ancestor_paths(rule["rel_path"])
        }
        seen = set()
        walk_errors = []
        if _directory_available(directory):
            for current, subdirectories, filenames in os.walk(directory, followlinks=False, onerror=walk_errors.append):
                checkpoint()
                current_path = Path(current)
                allowed = []
                for name in subdirectories:
                    child = current_path / name
                    if ignored_directory(name) or child.is_symlink():
                        continue
                    relative = child.relative_to(directory).as_posix()
                    if relative in include_ancestors or rules.action(relative, "dir") == "include":
                        allowed.append(name)
                subdirectories[:] = sorted(allowed)
                for filename in sorted(filenames):
                    source = current_path / filename
                    if ignored_file(filename) or source.suffix.casefold() not in MEDIA_EXTENSIONS:
                        continue
                    relative = source.relative_to(directory).as_posix()
                    if rules.action(relative, "file") != "include":
                        continue
                    checkpoint()
                    seen.add(relative)
                    if self._scan_file(root, source, relative, existing.get(relative), summary, checkpoint):
                        progress({"stage": "扫描", "root_id": root_id, "path": relative, "scanned": summary["scanned"], "clips": summary["clips"]})
        if walk_errors:
            summary["errors"].extend({"path": str(error.filename), "error": str(error)} for error in walk_errors)
        else:
            checkpoint()
            missing = [row["id"] for path, row in existing.items() if row["online"] and not row["hidden"] and path not in seen]
            if missing:
                with self.db.connect(write=True) as conn:
                    conn.executemany("UPDATE files SET online=0 WHERE id=? AND NOT hidden", [(file_id,) for file_id in missing])
                summary["offline"] += len(missing)

    def _scan_file(self, root: dict[str, Any], source: Path, relative: str, old: dict | None, summary: dict, checkpoint: Callable) -> bool:
        interrupted = False

        def file_checkpoint() -> None:
            nonlocal interrupted
            try:
                checkpoint()
            except BaseException:
                interrupted = True
                raise

        try:
            stat = self._source_stat(source, Path(root["path"]))
            if old and not old["needs_analysis"] and old["size"] == stat.st_size and old["mtime_ns"] == stat.st_mtime_ns and (
                    old["content_hash"] and old["content_hash"] == content_hash(source)):
                # Backfill old indexes on an explicit scan, never on a library GET or cache hit.
                missing = old["media_type"] == "video" and old["video_metadata_json"] is None
                if missing or not old["online"]:
                    metadata = _video_fields_json(_video_metadata(source)) if missing else None
                    with self.db.connect(write=True) as conn:
                        conn.execute("""UPDATE files SET online=1, video_metadata_json=coalesce(?,video_metadata_json)
                                        WHERE id=? AND size=? AND mtime_ns=?""",
                                     (metadata, old["id"], stat.st_size, stat.st_mtime_ns))
                summary["unchanged"] += 1
                return False
            file_id = old["id"] if old else _identifier(root["id"], relative)
            row = self._file_metadata(root, relative, file_id, stat)
            clips = self._analyze_file(row, source, stat, summary["errors"], file_checkpoint)
            with self.db.connect(write=True) as conn:
                reported = self._write_files(conn, [(row, clips)], root)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            if interrupted:
                raise
            summary["errors"].append({"path": relative, "error": str(exc)})
            if old and old["online"]:
                with self.db.connect(write=True) as conn:
                    conn.execute("UPDATE files SET online=0 WHERE id=?", (old["id"],))
                summary["offline"] += 1
            return False
        if reported:
            summary["scanned"] += 1
            summary["clips"] += len(clips)
        return reported

    @staticmethod
    def _source_stat(source: Path, directory: Path) -> os.stat_result:
        info = source.stat(follow_symlinks=False)
        if source.is_symlink() or not source.is_file() or not source.resolve(strict=True).is_relative_to(directory):
            raise ValueError("素材已离开挂载目录或不是普通文件")
        return info

    @staticmethod
    def _file_metadata(root: dict, relative: str, file_id: str, info: os.stat_result) -> dict:
        path = Path(relative)
        return {
            "id": file_id, "root_id": root["id"], "path": relative, "event": path.parent.name or root["label"],
            "media_type": "video" if path.suffix.casefold() in VIDEO_EXTENSIONS else "image",
            "size": info.st_size, "mtime_ns": info.st_mtime_ns,
            "fingerprint": _identifier(info.st_size, info.st_mtime_ns),
        }

    def _analyze_file(self, file: dict, source: Path, info: os.stat_result, errors: list[dict], checkpoint: Callable) -> list[dict]:
        file["content_hash"] = content_hash(source)
        file["fingerprint"] = file["content_hash"]
        clips = self._prepare_clips(file, source, errors, checkpoint)
        refreshed = source.stat(follow_symlinks=False)
        if (refreshed.st_size, refreshed.st_mtime_ns) != (info.st_size, info.st_mtime_ns):
            raise ValueError("扫描期间素材发生变化，需重扫")
        return clips

    def _cache(self, row: dict[str, Any]) -> Path:
        version = row.get("content_hash") or _identifier(row["size"], row["mtime_ns"])
        return self.cache_dir / row.get("file_id", row["id"]) / version

    def _prepare_clips(self, file: dict, source: Path, errors: list[dict], checkpoint: Callable) -> list[dict]:
        cache = self._cache(file)
        media_type = file["media_type"]
        if media_type == "video":
            file.update(_video_metadata(source))
            windows = _windows(file["duration"])
        else:
            windows = iter(((0.0, 0.0),))
        relative = file["path"]
        clips = []
        metadata_tags = match_tags(relative)
        for index, (start, end) in enumerate(windows):
            checkpoint()
            clip_id = _identifier(file["id"], index)
            cover = cache / f"{clip_id}.jpg"
            if media_type == "video":
                vision_image = cache / f"{clip_id}-grid.jpg"
                _video_covers(source, cover=cover, grid=vision_image, start=start, end=end, stream_index=file["stream_index"])
            else:
                vision_image = cover
                file.update(_photo_cover(_image_for_processing(source, cache), cover))
            description, tag_source = self._describe(file["root_id"], vision_image, media_type, relative, errors)
            caption = str(description.get("caption") or "")
            ocr_text = str(description.get("ocr_text") or "")
            open_tags = list(dict.fromkeys(str(tag).strip() for tag in description.get("open_tags", []) if str(tag).strip()))
            inferred = infer_image_role(f"{relative} {caption}", ocr_text, open_tags) if media_type == "image" else None
            role = "broll_video" if media_type == "video" else "kenburns_photo"
            if inferred == "overlay_sticker" or (media_type == "image" and description.get("media_role") == "overlay_sticker"):
                role = "overlay_sticker"
            tags = dict.fromkeys(metadata_tags, "metadata")
            tags.update(dict.fromkeys(match_tags(caption, ocr_text, *open_tags), "alias"))
            tags.update(dict.fromkeys(open_tags, "vlm"))
            domains = Counter(domain for tag in tags if (domain := domain_for(tag)))
            if role == "overlay_sticker" and ("social_proof" in domains or not domains):
                domain = "social_proof"
            else:
                domain = domains.most_common(1)[0][0] if domains else description.get("domain_group")
            clips.append({
                "id": clip_id, "file_id": file["id"], "in_sec": start, "out_sec": end,
                "media_role": role, "caption": caption, "ocr_text": ocr_text,
                "perspective": description.get("perspective"), "shot": description.get("shot"),
                "light": description.get("light"), "domain_group": domain,
                "subject_x": min(1.0, max(0.0, float(description.get("subject_x", 0.5)))),
                "usable": bool(description.get("usable", True)), "open_tags_json": json.dumps(open_tags, ensure_ascii=False),
                "tag_source": tag_source, "tags": tags, "cover": cover, "vector": None,
            })
        if not file.get("shot_at"):
            file["shot_at"] = datetime.fromtimestamp(file["mtime_ns"] / 1e9, tz=timezone.utc).isoformat()
        for batch in itertools.batched(clips, 8):
            checkpoint()
            try:
                vectors = self.models.embed_images([clip["cover"] for clip in batch])
                if len(vectors) != len(batch):
                    raise ValueError("图像向量数与镜头数不一致")
                for clip, vector in zip(batch, vectors, strict=True):
                    vector = np.asarray(vector, dtype=np.float32)
                    if vector.ndim == 1 and np.isfinite(vector).all() and np.any(vector):
                        clip["vector"] = vector
                    else:
                        errors.append({"path": relative, "stage": "embedding", "error": "无效图像向量"})
            except (ImportError, OSError, RuntimeError, ValueError) as exc:
                errors.append({"path": relative, "stage": "embedding", "error": str(exc)})
        return clips

    def _describe(self, root_id: str, image: Path, media_type: str, relative: str, errors: list[dict]) -> tuple[dict, str]:
        root = self._root(root_id)
        from .workspaces import remote_allowed
        if root and root["enabled"] and root["allow_api"] and remote_allowed(self.db):
            config = self.settings.private()["vlm"]
            if config.get("provider") == "openai_compatible" and all(config.get(key) for key in ("base_url", "api_key", "model")):
                try:
                    return self._describe_remote(config, image, media_type), "api"
                except (OSError, RuntimeError, ValueError) as exc:
                    errors.append({"path": relative, "stage": "vlm_api", "error": str(exc)})
        try:
            return self.models.describe(image, media_type), "vlm"
        except (ImportError, OSError, RuntimeError, ValueError) as exc:
            errors.append({"path": relative, "stage": "vlm_local", "error": str(exc)})
            return {}, "metadata"

    @staticmethod
    def _describe_remote(config: dict, image: Path, media_type: str) -> dict:
        url = validate_base_url(config["base_url"])
        if not url.endswith("/chat/completions"):
            if "/" not in url.split("://", 1)[1]:
                url += "/v1"
            url += "/chat/completions"
        image_uri = "data:image/jpeg;base64," + base64.b64encode(image.read_bytes()).decode("ascii")
        try:
            response = requests.post(
                url,
                headers={"Authorization": f"Bearer {config['api_key']}"},
                json={
                    "model": config["model"], "temperature": 0, "max_tokens": 800,
                    "messages": [{"role": "user", "content": [
                        {"type": "text", "text": description_prompt(media_type)},
                        {"type": "image_url", "image_url": {"url": image_uri}},
                    ]}],
                },
                timeout=(8, 60), allow_redirects=False,
            )
        except requests.RequestException as exc:
            raise RuntimeError(f"VLM API 请求失败（{type(exc).__name__}）") from None
        if not 200 <= response.status_code < 300:
            raise RuntimeError(f"VLM API 返回 HTTP {response.status_code}")
        try:
            content = response.json()["choices"][0]["message"]["content"]
            if not isinstance(content, str):
                raise ValueError("VLM content must be text")
            return parse_description(content, media_type)
        except (KeyError, TypeError, IndexError, ValueError):
            raise RuntimeError("VLM API 返回的描述格式无效") from None

    def _write_files(self, conn: sqlite3.Connection, entries: Iterable[tuple[dict, list[dict]]], root: dict) -> bool:
        mounted = conn.execute("SELECT * FROM roots WHERE id=?", (root["id"],)).fetchone()
        if not mounted or not mounted["enabled"] or mounted["path"] != root["path"]:
            return False
        entries = list(entries)
        paths = {path for file, _ in entries for path in (file["path"], *_ancestor_paths(file["path"]))}
        # A rule commit can run while media analysis is in progress. Resolve
        # eligibility and assignments again under the same transaction as the upsert.
        relevant = {
            row["rel_path"]: _root_rule(row)
            for row in conn.execute("""
                SELECT * FROM root_rules
                WHERE root_id=? AND rel_path IN (SELECT value FROM json_each(?))
            """, (root["id"], json.dumps(sorted(paths), ensure_ascii=False)))
        }
        rules = _ScanRules(dict(mounted), relevant)
        labels = _custom_domain_labels(conn)
        wrote = False
        for file, clips in entries:
            if rules.action(file["path"], "file") != "include":
                continue
            domain, tags = rules.assignment(file["path"])
            tags = _assignment_tags(domain, tags, labels)
            # Replacing bytes under the same relative path never carries prior releases over.
            if conn.execute("""SELECT 1 FROM files WHERE id=:id AND
                              (size<>:size OR mtime_ns<>:mtime_ns OR fingerprint<>:fingerprint)""", file).fetchone():
                reset = "approved_hash=NULL,publish_consent='unknown',minor_guardian_consent='na',redacted_asset_hash=NULL"
                conn.execute(f"UPDATE clips SET {reset} WHERE file_id=?", (file["id"],))
                conn.execute(f"UPDATE files SET {reset},reusable=0 WHERE id=?", (file["id"],))
            conn.execute("""
                INSERT INTO files(id,root_id,path,event,media_type,size,mtime_ns,duration,width,height,fps,shot_at,online,
                                  fingerprint,video_metadata_json,content_hash)
                VALUES(:id,:root_id,:path,:event,:media_type,:size,:mtime_ns,:duration,:width,:height,:fps,:shot_at,1,
                       :fingerprint,:video_metadata_json,:content_hash)
                ON CONFLICT(id) DO UPDATE SET event=excluded.event, media_type=excluded.media_type, size=excluded.size,
                     mtime_ns=excluded.mtime_ns, duration=excluded.duration, width=excluded.width, height=excluded.height,
                     fps=excluded.fps, shot_at=excluded.shot_at, online=1, fingerprint=excluded.fingerprint,
                     video_metadata_json=excluded.video_metadata_json,content_hash=excluded.content_hash
            """, {**file, "video_metadata_json": _video_fields_json(file) if file["media_type"] == "video" else None})
            previous = {row["id"] for row in conn.execute("SELECT id FROM clips WHERE file_id=?", (file["id"],))}
            stale = previous - {clip["id"] for clip in clips}
            # A temporarily shorter replacement must not cascade-delete feedback or references.
            conn.executemany("UPDATE clips SET retired=1 WHERE id=?", [(clip_id,) for clip_id in stale])
            for clip in clips:
                self._write_clip(conn, clip, domain, tags)
            wrote = True
        return wrote

    def _write_clip(self, conn: sqlite3.Connection, clip: dict, domain: str | None, inherited_tags: tuple[str, ...]) -> None:
        clip_id = clip["id"]
        conn.execute("""
            INSERT INTO clips(id,file_id,in_sec,out_sec,media_role,caption,ocr_text,perspective,shot,light,domain_group,
                              domain_group_source,subject_x,usable,open_tags_json,tag_source)
            VALUES(:id,:file_id,:in_sec,:out_sec,:media_role,:caption,:ocr_text,:perspective,:shot,:light,:domain_group,
                   :domain_group_source,:subject_x,:usable,:open_tags_json,:tag_source)
            ON CONFLICT(id) DO UPDATE SET retired=0, in_sec=excluded.in_sec, out_sec=excluded.out_sec,
                 media_role=CASE WHEN clips.media_role_source='user' THEN clips.media_role ELSE excluded.media_role END,
                 caption=excluded.caption, ocr_text=excluded.ocr_text, perspective=excluded.perspective,
                 shot=excluded.shot, light=excluded.light,
                 domain_group=CASE WHEN clips.domain_group_source='user' THEN clips.domain_group ELSE excluded.domain_group END,
                 domain_group_source=CASE WHEN clips.domain_group_source='user' THEN 'user' ELSE excluded.domain_group_source END,
                 subject_x=excluded.subject_x,
                 usable=excluded.usable, open_tags_json=excluded.open_tags_json, tag_source=excluded.tag_source
        """, {**clip, "domain_group": clip["domain_group"], "domain_group_source": "auto"})
        conn.execute("DELETE FROM clip_tags WHERE clip_id=? AND state='auto' AND source!='user'", (clip_id,))
        conn.executemany("""
            INSERT INTO clip_tags(clip_id,tag,source,state) VALUES(?,?,?,'auto') ON CONFLICT(clip_id,tag) DO NOTHING
        """, [(clip_id, tag, source) for tag, source in clip["tags"].items()])
        conn.execute("UPDATE clips SET rule_domain=? WHERE id=? AND domain_group_source!='user'", (domain, clip_id))
        conn.execute("DELETE FROM rule_tags WHERE clip_id=?", (clip_id,))
        conn.executemany("INSERT INTO rule_tags VALUES (?,?)", [(clip_id, tag) for tag in inherited_tags])
        if clip["vector"] is not None:
            self.db.put_vector(conn, clip_id, clip["vector"], self.models.embedding_space)
        else:
            conn.execute("DELETE FROM vectors WHERE clip_id=?", (clip_id,))

    @staticmethod
    def _tags(conn: sqlite3.Connection, clip_ids: Iterable[str]) -> dict[str, list[dict]]:
        result = defaultdict(list)
        for batch in itertools.batched(clip_ids, SEMANTIC_BATCH):
            placeholders = ",".join("?" for _ in batch)
            for row in conn.execute(
                f"SELECT clip_id,tag,source,state FROM effective_tags WHERE clip_id IN ({placeholders}) ORDER BY tag",
                batch,
            ):
                result[row["clip_id"]].append({key: row[key] for key in ("tag", "source", "state")})
        return result

    @staticmethod
    def _public_clip(row: sqlite3.Row, tags: list[dict]) -> dict[str, Any]:
        clip = dict(row)
        if metadata := clip.pop("video_metadata_json", None):
            values = json.loads(metadata)
            clip.update({field: values[field] for field in _VIDEO_FIELDS if field in values})
        clip["contains_minor"] = bool(clip.pop("file_minor") or clip["contains_minor"])
        clip["event_id"] = clip["event_id"] or clip["file_event_id"]
        if clip["publish_consent"] == "unknown" or clip["file_publish_consent"] == "denied":
            clip["publish_consent"] = clip["file_publish_consent"]
        if clip["minor_guardian_consent"] == "na":
            clip["minor_guardian_consent"] = clip["file_guardian_consent"]
        clip["redacted_asset_hash"] = clip["redacted_asset_hash"] or clip["file_redacted_asset_hash"]
        if domain := clip.pop("rule_domain", None):
            clip.update(domain_group=domain, domain_group_source="rule")
        clip["path"] = str(Path(clip["root_path"]) / clip["relative_path"])
        for key in ("online", "enabled", "detached", "usable", "manual_hidden", "reusable"):
            clip[key] = bool(clip[key])
        if clip.pop("retired"):
            clip["online"] = False
        clip["open_tags"] = json.loads(clip.pop("open_tags_json") or "[]")
        clip["tags"] = [entry["tag"] for entry in tags if entry["state"] != "rejected"]
        clip["tag_details"] = tags
        return clip

    def get_clips(self, ids: list[str]) -> list[dict]:
        with self.db.connect() as conn:
            rows = conn.execute(f"{CLIP_SELECT} WHERE c.id IN (SELECT value FROM json_each(?))", (json.dumps(ids),)).fetchall()
            tags = self._tags(conn, ids)
            clips = [self._public_clip(row, tags[row["id"]]) for row in rows]
        # Stat only requested references and never hold SQLite open across network I/O.
        availability = {}
        for clip in clips:
            path = Path(clip["path"])
            if path not in availability:
                try:
                    availability[path] = not path.is_symlink() and path.is_file()
                except OSError:
                    availability[path] = False
            clip["online"] &= availability[path]
        return clips

    def get_clip(self, clip_id: str) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            row = conn.execute(f"{CLIP_SELECT} WHERE c.id=?", (clip_id,)).fetchone()
            if row is None:
                return None
            return self._public_clip(row, self._tags(conn, [clip_id])[clip_id])

    def _resolve_source(self, clip: dict | None) -> Path:
        if not clip or not clip["online"]:
            raise FileNotFoundError("素材已离线")
        root = Path(clip["root_path"])
        source = Path(clip["path"])
        if not _directory_available(root) or source.is_symlink():
            raise FileNotFoundError("挂载目录已离线，或原素材已改变")
        try:
            resolved = source.resolve(strict=True)
        except (OSError, RuntimeError):
            raise FileNotFoundError("原素材已离线") from None
        if not resolved.is_relative_to(root) or not resolved.is_file():
            raise FileNotFoundError("原素材不在挂载目录")
        return resolved

    def mounted_clip(self, clip_id: str) -> dict[str, Any]:
        from .dialogue import MissingMedia, media_record

        # Keep detached roots available to existing edits, but revoke public downloads.
        clip = media_record(self, clip_id)
        if clip["detached"]:
            raise MissingMedia("素材根目录已解除挂载")
        return clip

    def source_path(self, clip_id: str, *, normalized: bool = False, mounted_only: bool = False) -> Path:
        clip = self.mounted_clip(clip_id) if mounted_only else self.get_clip(clip_id)
        source = self._resolve_source(clip)
        return _image_for_processing(source, self._cache(clip)) if normalized else source

    def cover_path(self, clip_id: str, kind: str = "cover") -> Path:
        from .dialogue import OfflineMedia, online_source

        if kind not in {"cover", "grid"}:
            raise ValueError("素材预览格式应为 cover 或 grid")
        clip = self.mounted_clip(clip_id)
        cache = self._cache(clip)
        cover = cache / f"{clip_id}.jpg"
        grid = cache / f"{clip_id}-grid.jpg"
        target = grid if kind == "grid" and clip["media_type"] == "video" else cover
        if target.is_file():
            if clip.get("content_hash"):
                try:
                    online_source(self, clip)
                except OfflineMedia:
                    # An offline preview may survive a missing mount. A changed
                    # online source raises ConsentViolation and must be reapproved.
                    pass
            return target
        source = online_source(self, clip)
        if clip["media_type"] == "image":
            _photo_cover(_image_for_processing(source, cache), cover)
        else:
            _video_covers(source, cover=cover, grid=grid, start=clip["in_sec"], end=clip["out_sec"],
                          stream_index=_video_metadata(source)["stream_index"])
        return target

    def query(
        self,
        q: str | None = None,
        *,
        domain_group: str | None = None,
        tag: str | None = None,
        media_role: str | None = None,
        event: str | None = None,
        root_id: str | None = None,
        usable: bool | None = None,
        limit: int = 50,
        offset: int = 0,
        view: str = "clips", rel_dir: str | None = None, recursive: bool = True,
        include_hidden: bool = False,
    ) -> list[dict[str, Any]]:
        if limit < 0 or offset < 0:
            raise ValueError("分页参数不能为负数")
        query = (q or "").strip().casefold()
        conditions = ["c.retired=0", "r.enabled=1", "r.detached=0", "f.online=1", "f.hidden=0"]
        parameters = []
        if not include_hidden:
            conditions.append("f.manual_hidden=0")
        if rel_dir is not None:
            clause, args = directory_clause(rel_dir, recursive)
            conditions.append(clause)
            parameters.extend(args)
        for column, value in (
            ("coalesce(c.rule_domain,c.domain_group)", domain_group), ("c.media_role", media_role), ("f.event", event),
            ("f.root_id", root_id), ("c.usable", usable),
        ):
            if value is not None:
                conditions.append(f"{column}=?")
                parameters.append(value)
        if tag:
            conditions.append("EXISTS (SELECT 1 FROM effective_tags ct WHERE ct.clip_id=c.id AND ct.tag=? AND ct.state!='rejected')")
            parameters.append(tag)
        sql = f"{CLIP_SELECT} WHERE {' AND '.join(conditions)} ORDER BY f.shot_at DESC, f.path, c.in_sec, c.id"
        if view == "files" and not query:
            parts = sql.split(" ORDER BY ", 1)
            sql = ("SELECT * FROM (" + parts[0].replace("SELECT c.*", "SELECT row_number() OVER "
                   "(PARTITION BY f.id ORDER BY c.in_sec,c.id) AS file_row, c.*", 1)
                   + ") WHERE file_row=1 ORDER BY shot_at DESC,relative_path,id")
        with self.db.connect() as conn:
            if not query:
                rows = conn.execute(f"{sql} LIMIT ? OFFSET ?", (*parameters, limit, offset)).fetchall()
                tags = self._tags(conn, (row["id"] for row in rows))
                return [self._public_clip(row, tags[row["id"]]) for row in rows]
            rows = conn.execute(sql, parameters).fetchall()
            all_tags = self._tags(conn, (row["id"] for row in rows))
        if not rows or not limit:
            return []
        query_tags = set(match_tags(query))
        query_vector = None
        if any(row["vec_row"] is not None for row in rows):
            try:
                vector = np.asarray(self.models.embed_texts([query])[0], dtype=np.float32)
                norm = float(np.linalg.norm(vector))
                if vector.ndim == 1 and math.isfinite(norm) and norm > 0:
                    query_vector = vector / norm
            except (ImportError, IndexError, OSError, RuntimeError, ValueError):
                # Caption/OCR and aliases remain searchable when inference is unavailable.
                pass
        by_vector = {}
        semantic = query_vector is not None
        if semantic:
            with self.db.connect() as conn:
                from .retrieval import MATRICES
                by_vector = MATRICES.score(self.db, conn, self.models.embedding_space, query_vector,
                                           {row["id"] for row in rows})
        candidates = []
        for row in rows:
            clip = self._public_clip(row, all_tags[row["id"]])
            searchable = " ".join([clip["relative_path"], clip["event"], clip["caption"], clip["ocr_text"], *clip["tags"], *clip["open_tags"]]).casefold()
            exact = query in searchable
            alias = not exact and query_tags.intersection(clip["tags"])
            vector_score = by_vector.get(clip["id"])
            if exact or alias or vector_score is not None:
                clip["score"] = round((vector_score or 0.0) + (0.7 if exact else 0.45 if alias else 0.0), 5)
                candidates.append(clip)
        candidates.sort(key=lambda clip: clip["score"], reverse=True)
        if view == "files":
            seen = set()
            candidates = [c for c in candidates if not (c["file_id"] in seen or seen.add(c["file_id"]))]
        return candidates[offset:offset + limit]
