"""Bounded folder review, pre-tagging and safe recovery for mounted media."""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import subprocess
from threading import Lock, Semaphore
from tempfile import NamedTemporaryFile
from time import monotonic
import unicodedata
from urllib.parse import urlencode
from uuid import uuid4

from PIL import Image, ImageOps

from .config import managed_directory, validate_root
from .db import Database
from .indexer import (
    HEIF_EXTENSIONS, IMAGE_EXTENSIONS, VIDEO_EXTENSIONS, AssetLibrary, _atomic_jpeg, _identifier, _media_command,
    find_mounted_root, ignored_directory, ignored_file, list_root_rules, mount_transaction,
)
from .processes import media_binary, tool_environment
from .taxonomy import DOMAIN_LABELS, match_custom_domain, read_custom_domains
from .triage_fs import (
    QUARANTINE, canonical_relative, descriptor_path, move_to_macos_trash, move_to_quarantine, open_entry,
    relative_parts, root_descriptor, volume_info,
)


_SESSION_SECONDS = 2 * 60 * 60
_LIST_DEPTH = 3
_LIST_LIMIT = 200
_SAMPLE_DEPTH = 4
_SAMPLE_LIMIT = 800
_THUMBNAILS = Semaphore(3)
_YEAR = re.compile(r"^[【\[（(]?\s*\d{2,4}\s*年\s*[】\]）)]?$")
_PORTRAIT = re.compile(r"写真|肖像|职业照|形象照|孕妇照|闺蜜照|私房|森系|^\d+[.月]\d+\s*(内景|外景)\s*\S+$")
_WEDDING = re.compile(r"婚礼|领证|订婚")
_BIRTHDAY = re.compile(r"生日|周岁|百日|满月|寿宴|\d+岁")
_ACTIVITY = re.compile(r"活动|开业|周年庆|大赛|庆典|美业|美容院")
_KEEP = re.compile(r"vlog|花絮|幕后|跟拍|旅拍|装修|开业|视察", re.IGNORECASE)
_CAMERA_SUCCESSORS = {
    "PRIVATE": {"M4ROOT", "AVCHD"},
    "M4ROOT": {"CLIP"},
    "AVCHD": {"BDMV"},
    "BDMV": {"STREAM"},
}


@dataclass(frozen=True)
class _Session:
    path: Path
    identity: tuple[int, int]
    expires_at: float
    is_local: bool


@dataclass(frozen=True)
class _Entry:
    name: str
    entry_type: str
    media_type: str | None


@dataclass
class _Probe:
    media: list[str] = field(default_factory=list)
    capped: bool = False
    direct_media: bool = False
    business_children: bool = False


def _media_type(name: str) -> str | None:
    suffix = Path(name).suffix.casefold()
    if suffix in VIDEO_EXTENSIONS:
        return "video"
    if suffix in IMAGE_EXTENSIONS:
        return "image"
    return None


def _listed_entry(entry: os.DirEntry) -> _Entry | None:
    if ignored_directory(entry.name):
        return None
    if entry.is_dir(follow_symlinks=False):
        return _Entry(entry.name, "dir", None)
    if not ignored_file(entry.name) and (kind := _media_type(entry.name)) and entry.is_file(follow_symlinks=False):
        return _Entry(entry.name, "file", kind)
    return None


def _directory_entries(descriptor: int) -> Iterator[_Entry]:
    try:
        with os.scandir(descriptor) as entries:
            for entry in entries:
                try:
                    visible = _listed_entry(entry)
                except OSError:
                    continue
                if visible is not None:
                    yield visible
    except OSError as error:
        raise FileNotFoundError("无法读取目录中的条目。") from error


def _camera_child(parent: str, name: str) -> bool:
    parent, name = parent.upper(), name.upper()
    if name in {"PRIVATE", "DCIM", "M4ROOT"}:
        return True
    if parent == "DCIM":
        return bool(re.fullmatch(r"\d{3}[A-Z0-9_]*", name))
    return name in _CAMERA_SUCCESSORS.get(parent, ())


def _probe(start: int, parts: tuple[str, ...], *, depth: int, limit: int) -> _Probe:
    result = _Probe()
    queued: deque[tuple[str, ...]] = deque([()])
    while queued:
        relative = queued.popleft()
        current = (*parts, *relative)
        try:
            with open_entry(start, relative) as target, os.scandir(target.descriptor) as entries:
                for entry in entries:
                    limit -= 1
                    try:
                        visible = _listed_entry(entry)
                    except OSError:
                        visible = None
                        result.capped = True
                    if visible and visible.media_type:
                        result.media.append("/".join((*current, visible.name)))
                        result.direct_media |= not relative
                    elif visible:
                        if not relative and not _camera_child(current[-1] if current else "", visible.name):
                            result.business_children = True
                        if len(relative) + 1 >= depth:
                            result.capped = True
                        else:
                            queued.append((*relative, visible.name))
                    if limit == 0:
                        result.capped = True
                        return result
        except (OSError, ValueError):
            result.capped = True
    return result


def classify_name(
    name: str, domains: list[dict], *, is_directory: bool = True, probe: _Probe | None = None,
) -> dict:
    if not is_directory:
        name = Path(name).stem
    container = is_directory and (
        bool(_YEAR.fullmatch(name)) or bool(probe and not probe.direct_media and probe.business_children)
    )
    domain = label = None
    theme = match_custom_domain(name, domains)
    keep = _KEEP.search(name)
    if theme:
        domain, label = theme["id"], theme["label"]
    elif _WEDDING.search(name):
        domain = "wedding_story"
    elif _BIRTHDAY.search(name):
        label = "生日跟拍"
    elif _ACTIVITY.search(name):
        label = "活动拍摄"
    elif keep:
        keyword = keep[0].casefold()
        if keyword in {"vlog", "花絮", "幕后"}:
            domain = "bts_grit"
        elif keyword in {"装修", "视察"}:
            domain = "studio_team"
        else:
            domain = "multi_shoot"
    if label and not domain:
        domain = next((custom["id"] for custom in domains if custom["label"] == label), None)
    label = label or DOMAIN_LABELS.get(domain)
    portrait = _PORTRAIT.search(name)
    if container:
        action, confidence, reason = "pending", "low", "container"
    elif label and portrait:
        action, confidence, reason = "pending", "conflict", "conflict"
    elif portrait:
        action, confidence, reason = "exclude", "high", "portrait"
    elif label:
        action, confidence, reason = "include", "high", "theme"
    else:
        action, confidence, reason = "pending", "low", "unclassified"
    return {
        "is_container": container, "action": action, "confidence": confidence, "reason": reason,
        "suggested_domain": domain, "suggested_domain_label": label,
    }


def _path_key(path: str | Path) -> tuple[str, ...]:
    # macOS commonly resolves case-only and Unicode-normalization aliases to the same path.
    return tuple(unicodedata.normalize("NFD", part).casefold() for part in Path(path).parts)


@dataclass
class _ProjectPaths:
    files: dict[tuple[str, ...], set[str]] = field(default_factory=lambda: defaultdict(set))
    folders: dict[tuple[str, ...], set[str]] = field(default_factory=lambda: defaultdict(set))

    def add(self, path: str, title: str) -> None:
        key = _path_key(path)
        self.files[key].add(title)
        for depth in range(1, len(key) + 1):
            self.folders[key[:depth]].add(title)

    def titles(self, path: Path, *, directory: bool) -> list[str]:
        key = _path_key(path)
        return sorted((self.folders if directory else self.files).get(key, ()))


def _project_paths(connection: sqlite3.Connection) -> _ProjectPaths:
    references = _ProjectPaths()
    for row in connection.execute("""
        SELECT ref.title, r.path || '/' || f.path AS source_path
        FROM project_clip_refs ref
        JOIN clips c ON c.id = ref.clip_id
        JOIN files f ON f.id = c.file_id
        JOIN roots r ON r.id = f.root_id
        UNION
        SELECT ref.title, archived.source_path
        FROM project_clip_refs ref JOIN unindexed_clip_paths archived ON archived.clip_id = ref.clip_id
        UNION
        SELECT title, source_path FROM delivery_sources
    """):
        references.add(row["source_path"], row["title"])
    return references


def _thumbnail_command(descriptor: int, *args: str) -> None:
    subprocess.run(
        [media_binary(args[0]), *args[1:]], env=tool_environment(), pass_fds=(descriptor,), stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=12, check=True,
    )


def _make_thumbnail(destination: Path, path: Path, descriptor: int) -> None:
    source = f"/dev/fd/{descriptor}"
    try:
        with _atomic_jpeg(destination) as temporary:
            if _media_type(path.name) == "video":
                _thumbnail_command(
                    descriptor, "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                    "-protocol_whitelist", "file,pipe", "-ss", "0", "-noaccurate_seek", "-skip_frame", "nokey",
                    "-i", source, "-map", "0:v:0", "-frames:v", "1", "-vf", "scale=360:-2", str(temporary),
                )
            elif path.suffix.casefold() in HEIF_EXTENSIONS:
                # sips requires a normal pathname and rewrites the name of a /dev/fd input.
                with NamedTemporaryFile(dir=destination.parent, suffix=path.suffix) as copied:
                    with os.fdopen(os.dup(descriptor), "rb") as image_file:
                        shutil.copyfileobj(image_file, copied)
                    copied.flush()
                    _media_command(
                        "/usr/bin/sips", "-s", "format", "jpeg", "-Z", "360", copied.name,
                        "--out", temporary, timeout=12,
                    )
            else:
                with os.fdopen(os.dup(descriptor), "rb") as image_file, Image.open(image_file) as image:
                    upright = ImageOps.exif_transpose(image)
                    upright.thumbnail((360, 360), Image.Resampling.LANCZOS)
                    upright.convert("RGB").save(temporary, quality=86)
            if not temporary.stat().st_size:
                raise ValueError("源文件没有可用的缩略画面。")
    except (OSError, subprocess.SubprocessError) as error:
        raise ValueError("无法生成素材缩略图。") from error


def _tags(values: list[str]) -> str:
    return json.dumps(list(dict.fromkeys(value.strip() for value in values if value.strip())), ensure_ascii=False)


class Triage:
    def __init__(self, db: Database, library: AssetLibrary):
        self.db = db
        self.library = library
        self._sessions: dict[str, _Session] = {}
        self._session_lock = Lock()

    def _session(self, sid: str) -> _Session:
        with self._session_lock:
            session = self._sessions.get(sid)
            if session is not None and session.expires_at <= monotonic():
                del self._sessions[sid]
                session = None
        if session is None:
            raise KeyError(sid)
        return session

    def create_session(self, *, path: str | None = None, root_id: str | None = None) -> dict:
        if (path is None) == (root_id is None):
            raise ValueError("须在 path 和 root_id 中填写一项。")
        with self.db.connect() as connection:
            if root_id is not None:
                root = connection.execute("SELECT * FROM roots WHERE id = ?", (root_id,)).fetchone()
                if root is None:
                    raise KeyError(root_id)
                path = root["path"]
            assert path is not None
            directory = validate_root(path, self.db.data_dir)
            if root_id is not None and directory != Path(path):
                raise FileNotFoundError(root_id)
            if root_id is None:
                root = find_mounted_root(connection, directory)
                if root is not None:
                    directory = Path(root["path"])
            domains = read_custom_domains(connection)
        from .workspaces import reserve_root
        reserve_root(self.db, directory)
        with root_descriptor(directory) as descriptor:
            info = os.fstat(descriptor)
            summary = dict.fromkeys(("directories", "files", "include", "exclude", "pending"), 0)
            for entry in _directory_entries(descriptor):
                directory_entry = entry.entry_type == "dir"
                summary["directories" if directory_entry else "files"] += 1
                summary[classify_name(entry.name, domains, is_directory=directory_entry)["action"]] += 1
        volume = volume_info(directory)
        now = monotonic()
        sid = uuid4().hex
        with self._session_lock:
            self._sessions = {key: value for key, value in self._sessions.items() if value.expires_at > now}
            self._sessions[sid] = _Session(directory, (info.st_dev, info.st_ino), now + _SESSION_SECONDS, volume["is_local"])
        return {
            "session_id": sid, "identity": f"{info.st_dev}:{info.st_ino}", "root_id": root["id"] if root else None, "path": str(directory),
            "label": root["label"] if root else directory.name,
            "default_domain": root["default_domain"] if root else None,
            "default_tags": json.loads(root["default_tags_json"]) if root else [],
            "unmatched_policy": root["unmatched_policy"] if root else "include",
            "volume": volume, "summary": summary,
        }

    def entries(self, sid: str, rel_path: str = "") -> dict:
        session = self._session(sid)
        requested = relative_parts(rel_path, allow_root=True)
        with self.db.connect() as connection:
            root = find_mounted_root(connection, session.path)
            rules = list_root_rules(connection, root["id"]) if root else {}
            domains = read_custom_domains(connection)
            project_paths = _project_paths(connection)
        with root_descriptor(session.path, session.identity) as root:
            parts, _ = canonical_relative(root, requested)
            initial = parts
            while True:
                with open_entry(root, parts) as target:
                    if not stat.S_ISDIR(target.info.st_mode):
                        raise ValueError("只能列出目录中的条目。")
                    current = sorted(_directory_entries(target.descriptor), key=lambda item: (item.name.casefold(), item.name))
                    if (
                        len(parts) - len(initial) < _SAMPLE_DEPTH and len(current) == 1
                        and current[0].entry_type == "dir"
                        and _camera_child(parts[-1] if parts else session.path.name, current[0].name)
                    ):
                        parts = (*parts, current[0].name)
                        continue
                    items = [
                        self._describe_entry(item, root, parts, session.path, rules, domains, project_paths)
                        for item in current
                    ]
                    break
        return {
            "rel_path": rel_path, "auto_expanded_path": "/".join(parts) if parts != initial else None,
            "entries": items,
        }

    @staticmethod
    def _describe_entry(
        item: _Entry, root: int, parts: tuple[str, ...], root_path: Path, rules: dict,
        domains: list[dict], projects: _ProjectPaths,
    ) -> dict:
        location = (*parts, item.name)
        relative = "/".join(location)
        directory = item.entry_type == "dir"
        probe = None
        if directory:
            try:
                with open_entry(root, location) as target:
                    probe = _probe(target.descriptor, location, depth=_LIST_DEPTH, limit=_LIST_LIMIT)
            except (OSError, ValueError):
                probe = _Probe(capped=True)
        return {
            "rel_path": relative, "name": item.name, "entry_type": item.entry_type, "media_type": item.media_type,
            "media_count": len(probe.media) if probe else 1, "media_count_capped": probe.capped if probe else False,
            **classify_name(item.name, domains, is_directory=directory, probe=probe),
            "rule": rules.get(relative), "in_use_by_projects": projects.titles(root_path.joinpath(*location), directory=directory),
        }

    def sample(self, sid: str, rel_path: str = "", count: int = 4) -> list[dict]:
        session = self._session(sid)
        parts = relative_parts(rel_path, allow_root=True)
        with root_descriptor(session.path, session.identity) as root, open_entry(root, parts) as target:
            if stat.S_ISDIR(target.info.st_mode):
                # Depth counts directory descents, with media still visible in the final directory.
                media = _probe(target.descriptor, parts, depth=_SAMPLE_DEPTH + 1, limit=_SAMPLE_LIMIT).media
            elif _media_type(parts[-1]):
                media = [rel_path]
            else:
                media = []
        media.sort(key=lambda name: (name.casefold(), name))
        if count < 1:
            raise ValueError("抽样数量必须大于零。")
        if len(media) > count:
            positions = [len(media) // 2] if count == 1 else [
                round(index * (len(media) - 1) / (count - 1)) for index in range(count)
            ]
            media = [media[index] for index in positions]
        return [{
            "rel_path": path, "name": Path(path).name, "media_type": _media_type(path),
            "thumb_url": f"/api/triage/sessions/{sid}/thumb?{urlencode({'rel_path': path})}",
            "stream_url": f"/api/triage/sessions/{sid}/stream?{urlencode({'rel_path': path})}",
        } for path in media]

    def open_stream(self, sid: str, rel_path: str) -> tuple[Path, int]:
        session = self._session(sid)
        parts = relative_parts(rel_path)
        if _media_type(parts[-1]) is None:
            raise FileNotFoundError(rel_path)
        with root_descriptor(session.path, session.identity) as root, open_entry(root, parts) as target:
            if not stat.S_ISREG(target.info.st_mode):
                raise FileNotFoundError(rel_path)
            return session.path.joinpath(*parts), os.dup(target.descriptor)

    def thumb(self, sid: str, rel_path: str) -> Path:
        path, descriptor = self.open_stream(sid, rel_path)
        try:
            info = os.fstat(descriptor)
            cache = managed_directory(self.db.data_dir, "media_cache", create=True)
            directory = managed_directory(cache, "triage_samples", create=True)
            filename = _identifier(path, info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size) + ".jpg"
            destination = directory / filename
            with _THUMBNAILS:
                if destination.is_symlink():
                    raise ValueError("工作台的缩略图缓存无效。")
                if not destination.is_file():
                    _make_thumbnail(destination, path, descriptor)
            return destination
        finally:
            os.close(descriptor)

    def commit(self, sid: str, payload: dict) -> dict:
        session = self._session(sid)
        with root_descriptor(session.path, session.identity) as root:
            rules = _canonical_rules(root, payload.get("rules", []))
        with mount_transaction(self.db, session.path) as (connection, existing):
            path = existing["path"] if existing else str(session.path)
            root_id = existing["id"] if existing else _identifier("root", session.path)
            label = payload.get("label")
            label = (label.strip() or session.path.name) if label is not None else (
                existing["label"] if existing else session.path.name
            )
            domain = payload.get("default_domain", existing["default_domain"] if existing else None)
            tags = _tags(payload["default_tags"]) if "default_tags" in payload else (
                existing["default_tags_json"] if existing else "[]"
            )
            policy = payload.get("unmatched_policy", existing["unmatched_policy"] if existing else "include")
            valid_domains = DOMAIN_LABELS.keys() | {row["id"] for row in read_custom_domains(connection)}
            if domain is not None and domain not in valid_domains:
                raise ValueError("挂载默认大类不存在。")
            if any(rule.get("domain_group") is not None and rule["domain_group"] not in valid_domains for rule in rules):
                raise ValueError("规则选择的大类不存在。")
            connection.execute("""
                INSERT INTO roots(id, path, label, default_domain, default_tags_json, unmatched_policy)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(path) DO UPDATE SET label=excluded.label, default_domain=excluded.default_domain,
                    enabled=CASE WHEN detached THEN 1 ELSE enabled END, detached=0,
                    default_tags_json=excluded.default_tags_json, unmatched_policy=excluded.unmatched_policy
            """, (root_id, path, label, domain, tags, policy))
            updated = datetime.now(timezone.utc).isoformat(timespec="seconds")
            connection.executemany("""
                INSERT INTO root_rules(id, root_id, rel_path, entry_type, action, domain_group, tags_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(root_id, rel_path) DO UPDATE SET entry_type=excluded.entry_type, action=excluded.action,
                    domain_group=excluded.domain_group, tags_json=excluded.tags_json, updated_at=excluded.updated_at
            """, [
                (
                    _identifier("root_rule", root_id, rule["rel_path"]), root_id, rule["rel_path"],
                    rule["entry_type"], rule["action"], rule.get("domain_group"), _tags(rule.get("tags", [])), updated,
                )
                for rule in rules
            ])
            self.library.sync_root_rules(connection, root_id)
        return {"root_id": root_id}

    def trash(self, sid: str, rel_paths: list[str], mode: str) -> dict:
        if mode not in {"macos_trash", "quarantine"}:
            raise ValueError("回收模式无效。")
        session = self._session(sid)
        result = {"moved": [], "blocked": [], "failed": []}
        moved_files = set()
        moved_directories = set()
        native = mode == "macos_trash"
        trash_supported = not native or volume_info(session.path)["trash_supported"]
        # The route holds the exclusive storage lock through the final index update.
        # Other clients cannot register references, but unrelated writes remain available.
        with self.db.connect() as connection:
            projects = _project_paths(connection)
            paths = [row["path"] for row in connection.execute("SELECT path FROM roots")]
        with root_descriptor(session.path, session.identity) as root:
            canonical_root = descriptor_path(root) or session.path
            indexed_roots = _canonical_index_roots(paths, session.path, canonical_root)
            for rel_path in dict.fromkeys(rel_paths):
                try:
                    parts = relative_parts(rel_path)
                    path = session.path.joinpath(*parts)
                    with open_entry(root, parts, same_device=True) as source:
                        directory = stat.S_ISDIR(source.info.st_mode)
                        references = projects.titles(path, directory=directory)
                        if references:
                            result["blocked"].append({"rel_path": rel_path, "in_use_by_projects": references})
                            continue
                        if not trash_supported:
                            raise ValueError("此卷不支持 macOS 废纸篓。")
                        effective_path = source.path_for_move(path, session.path)
                        if native:
                            destination = move_to_macos_trash(effective_path, is_directory=directory)
                        else:
                            destination = move_to_quarantine(
                                root, session.path, effective_path.relative_to(session.path).parts, source, local=session.is_local,
                            )
                        result["moved"].append({
                            "rel_path": rel_path, "destination": str(destination) if destination is not None else None,
                        })
                        moved_path = canonical_root / effective_path.relative_to(session.path)
                        (moved_directories if directory else moved_files).add(moved_path.parts)
                except (OSError, ValueError, RuntimeError) as error:
                    detail = error.strerror or str(error) if isinstance(error, OSError) else str(error)
                    result["failed"].append({"rel_path": rel_path, "error": detail})
        if moved_files or moved_directories:
            with self.db.connect(write=True) as connection:
                _remove_indexes(connection, indexed_roots, moved_files, moved_directories)
        return result

    def reveal_quarantine(self, sid: str) -> dict:
        session = self._session(sid)
        with root_descriptor(session.path, session.identity) as root:
            try:
                with open_entry(root, (QUARANTINE,), same_device=True) as target:
                    if not stat.S_ISDIR(target.info.st_mode):
                        raise FileNotFoundError(QUARANTINE)
            except (OSError, ValueError) as error:
                raise FileNotFoundError(QUARANTINE) from error
        path = session.path / QUARANTINE
        subprocess.run(["/usr/bin/open", "-a", "Finder", str(path)], env=tool_environment(), check=True, timeout=8)
        return {"path": str(path)}


def _canonical_rules(root: int, rules: list[dict]) -> list[dict]:
    canonical = []
    seen = set()
    for rule in rules:
        parts, existing_kind = canonical_relative(root, relative_parts(rule["rel_path"]), allow_missing=True)
        entry_type = rule["entry_type"]
        if entry_type == "file" and ignored_file(parts[-1]):
            raise ValueError("规则不能引用已忽略的文件。")
        if existing_kind and existing_kind != entry_type:
            raise ValueError("规则类型与磁盘上的目标不一致。")
        relative = "/".join(parts)
        if relative in seen:
            raise ValueError("同一相对路径不能重复提交规则。")
        seen.add(relative)
        canonical.append({**rule, "rel_path": relative})
    return canonical


def _canonical_index_roots(paths: list[str], session_path: Path, canonical_root: Path) -> dict[str, Path]:
    """Resolve aliases for intersecting mounts before moving their contents."""
    session_key = _path_key(session_path)
    roots = {str(session_path): canonical_root}
    for raw in paths:
        if raw == str(session_path):
            continue
        path = Path(raw)
        key = _path_key(path)
        shared = min(len(key), len(session_key))
        if key[:shared] != session_key[:shared]:
            continue
        roots[raw] = path
        try:
            with root_descriptor(path) as descriptor:
                roots[raw] = descriptor_path(descriptor) or path
        except FileNotFoundError:
            continue
    return roots


def _remove_indexes(
    connection: sqlite3.Connection, roots: dict[str, Path], moved_files: set[tuple[str, ...]],
    moved_directories: set[tuple[str, ...]],
) -> None:
    def was_moved(root: str, relative: str) -> bool:
        if root not in roots:
            return False
        key = (roots[root] / relative).parts
        return key in moved_files or any(key[:size] in moved_directories for size in range(1, len(key) + 1))

    connection.create_function("triage_was_moved", 2, was_moved, deterministic=True)
    connection.execute("""
        UPDATE files SET online=0 WHERE id IN (
            SELECT f.id FROM files f JOIN roots r ON r.id = f.root_id
            WHERE triage_was_moved(r.path, f.path)
        )
    """)
