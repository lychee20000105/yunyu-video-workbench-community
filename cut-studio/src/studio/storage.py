"""Inventory and clean the Studio-owned cache trees without following links."""

from __future__ import annotations

import errno
import fcntl
import os
import re
import shutil
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from .config import _open_private
from .db import Database
from .timeline import ID_PATTERN


StorageTarget = Literal["proxies", "media_cache", "temp_and_orphans", "models"]
_LABELS = {
    "proxies": "540p 视频与图片预览代理",
    "media_cache": "封面与四宫格缩略图缓存",
    "temp_and_orphans": "临时语音请求、图卡缓存与孤儿目录",
    "projects": "混剪工程配音与已导出成片",
    "models": "本地 AI 模型权重 (MLX / SigLIP)",
}


class StorageCategory(BaseModel):
    label: str
    bytes: int
    file_count: int
    cleanable: bool


class StorageCategories(BaseModel):
    proxies: StorageCategory
    media_cache: StorageCategory
    temp_and_orphans: StorageCategory
    projects: StorageCategory
    models: StorageCategory


class StorageStatus(BaseModel):
    data_dir: str
    disk_total_bytes: int
    disk_free_bytes: int
    categories: StorageCategories


class StorageClearRequest(BaseModel):
    targets: list[StorageTarget]


class StorageClearResult(BaseModel):
    freed_bytes: int
    storage: StorageStatus


class StorageBusy(RuntimeError):
    pass


@contextmanager
def storage_process_lock(db: Database, *, exclusive: bool = False) -> Iterator[None]:
    """Prevent cleanup while a separate Studio CLI command uses the data directory."""
    db.initialize()
    descriptor = _open_private(db.data_dir / ".storage.lock", os.O_RDWR | os.O_CREAT)
    try:
        mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        try:
            fcntl.flock(descriptor, mode | fcntl.LOCK_NB)
        except BlockingIOError:
            message = "有工作台命令正在使用存储，请稍后再试。" if exclusive else "正在清理存储，请稍后再试。"
            raise StorageBusy(message) from None
        yield
    finally:
        os.close(descriptor)


@dataclass
class _Usage:
    bytes: int = 0
    file_count: int = 0


@contextmanager
def _directory(path: str | Path, parent: int | None = None) -> Iterator[int | None]:
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    except OSError as error:
        if error.errno not in {errno.ENOENT, errno.ENOTDIR, errno.ELOOP}:
            raise
        yield None
        return
    try:
        yield descriptor
    finally:
        os.close(descriptor)


def _inspect_tree(
    parent: int, name: str, device: int, usage: _Usage, *, clear: bool = False,
    prune: bool = False, exclude: str | None = None, protected: frozenset[tuple[int, int]],
    keep_converted: bool = False,
) -> None:
    with _directory(name, parent) as directory:
        if directory is None or os.fstat(directory).st_dev != device:
            return
        excluded_info = None
        if exclude is not None:
            try:
                excluded_info = os.stat(exclude, dir_fd=directory, follow_symlinks=False)
            except FileNotFoundError:
                pass
            if excluded_info is not None and not stat.S_ISDIR(excluded_info.st_mode):
                excluded_info = None
        with os.scandir(directory) as entries:
            for entry in entries:
                try:
                    info = entry.stat(follow_symlinks=False)
                    if keep_converted and entry.name.casefold() == "image.jpg":
                        continue
                    if info.st_dev != device or (info.st_dev, info.st_ino) in protected:
                        continue
                    if excluded_info is not None and os.path.samestat(info, excluded_info):
                        continue
                    if stat.S_ISDIR(info.st_mode):
                        _inspect_tree(directory, entry.name, device, usage, clear=clear, prune=clear,
                                      protected=protected, keep_converted=keep_converted)
                    elif stat.S_ISREG(info.st_mode):
                        if clear:
                            os.unlink(entry.name, dir_fd=directory)
                        if not clear or info.st_nlink == 1:
                            usage.bytes += info.st_size
                        usage.file_count += 1
                    elif clear and stat.S_ISLNK(info.st_mode):
                        os.unlink(entry.name, dir_fd=directory)
                except FileNotFoundError:
                    continue
    if prune:
        try:
            os.rmdir(name, dir_fd=parent)
        except OSError as error:
            if error.errno not in {errno.ENOENT, errno.ENOTDIR, errno.ENOTEMPTY, errno.EEXIST}:
                raise


def _project_inodes(projects: int, ids: set[str]) -> set[tuple[int, int]]:
    identities = set()
    for project_id in ids:
        if re.fullmatch(ID_PATTERN, project_id):
            try:
                info = os.stat(project_id, dir_fd=projects, follow_symlinks=False)
            except FileNotFoundError:
                continue
            if stat.S_ISDIR(info.st_mode):
                identities.add((info.st_dev, info.st_ino))
    return identities


def _legacy_delivery(data: int) -> bool:
    # Older native projects have no resource manifest. Conservatively protect their
    # normalized HEIC images without opening user edits or walking original media.
    with _directory("projects", data) as projects:
        if projects is None:
            return False
        for name in os.listdir(projects):
            if not re.fullmatch(ID_PATTERN, name):
                continue
            with _directory(name, projects) as project:
                if project is None:
                    continue
                with _directory("handoff", project) as deliveries:
                    if deliveries is None:
                        continue
                    for child in os.listdir(deliveries):
                        with _directory(child, deliveries) as export:
                            if export is not None and "manifest.json" not in os.listdir(export):
                                return True
    return False


class StorageManager:
    def __init__(self, db: Database):
        self.db = db

    def _collect(self, usage: dict[str, _Usage], *, clear: bool = False) -> None:
        self.db.initialize()
        with self.db.connect() as conn:
            project_rows = conn.execute("SELECT id, output_path FROM projects").fetchall()
            dependencies = conn.execute("""SELECT path FROM project_exports UNION SELECT path FROM preserved_exports
                UNION SELECT source_path FROM delivery_sources UNION SELECT source_path FROM preserved_sources
                UNION SELECT manifest FROM delivery_sources UNION SELECT manifest FROM preserved_sources""").fetchall()
        with _directory(self.db.data_dir) as data:
            if data is None:
                raise FileNotFoundError(self.db.data_dir)
            device = os.fstat(data).st_dev
            # The CLI may place registered renders outside their projects' directories.
            outputs = {}
            for row in project_rows:
                if not row["output_path"]:
                    continue
                try:
                    output = Path(row["output_path"]).resolve(strict=True)
                    if output.suffix.lower() != ".mp4" or not output.is_relative_to(self.db.data_dir):
                        continue
                    info = output.stat()
                except (OSError, RuntimeError, ValueError):
                    continue
                if stat.S_ISREG(info.st_mode) and info.st_dev == device:
                    outputs[(info.st_dev, info.st_ino)] = info.st_size
            dependencies_in_use = set(outputs)
            for row in dependencies:
                try:
                    target = Path(row[0]).resolve(strict=True)
                    if target.is_relative_to(self.db.data_dir):
                        stat_result = target.stat()
                        dependencies_in_use.add((stat_result.st_dev, stat_result.st_ino))
                except (ValueError, OSError, RuntimeError):
                    continue
            protected = frozenset(dependencies_in_use)
            if "projects" in usage:
                usage["projects"].bytes += sum(outputs.values())
                usage["projects"].file_count += len(outputs)
            for name in ("proxies", "media_cache", "models"):
                if name in usage:
                    _inspect_tree(data, name, device, usage[name], clear=clear, protected=protected,
                                  keep_converted=name == "media_cache" and _legacy_delivery(data))
            temporary = usage.get("temp_and_orphans")
            if temporary is not None:
                _inspect_tree(data, "voice_requests", device, temporary, clear=clear, protected=protected)
                with os.scandir(data) as entries:
                    for entry in entries:
                        if entry.name.startswith(("verify", "spike_")):
                            _inspect_tree(data, entry.name, device, temporary, clear=clear, prune=clear, protected=protected)
            if temporary is None and "projects" not in usage:
                return
            project_ids = {row["id"] for row in project_rows}
            with _directory("projects", data) as projects:
                if projects is None or os.fstat(projects).st_dev != device:
                    return
                # Match filesystem identity so case-only aliases on APFS remain live.
                live = _project_inodes(projects, project_ids)
                with os.scandir(projects) as entries:
                    for entry in entries:
                        project_id = entry.name
                        if not re.fullmatch(ID_PATTERN, project_id):
                            continue
                        try:
                            info = entry.stat(follow_symlinks=False)
                        except FileNotFoundError:
                            continue
                        if not stat.S_ISDIR(info.st_mode) or info.st_dev != device:
                            continue
                        if project_id not in project_ids and (info.st_dev, info.st_ino) not in live:
                            # Even a restored database may lack a delivered project row.
                            with _directory(project_id, projects) as orphan:
                                if orphan is not None and any(name == "handoff" or name.lower().endswith(
                                        (".mp4", ".fcpxml", ".concat")) for name in os.listdir(orphan)):
                                    continue
                            if temporary is not None:
                                _inspect_tree(projects, project_id, device, temporary, clear=clear, prune=clear,
                                              protected=protected)
                            continue
                        if "projects" in usage:
                            _inspect_tree(projects, project_id, device, usage["projects"], exclude="widgets",
                                          protected=protected)
                        if temporary is not None:
                            with _directory(project_id, projects) as project:
                                if project is not None and os.fstat(project).st_dev == device:
                                    _inspect_tree(project, "widgets", device, temporary, clear=clear, protected=protected)

    def status(self) -> StorageStatus:
        usage = {name: _Usage() for name in _LABELS}
        self._collect(usage)
        disk = shutil.disk_usage(self.db.data_dir)
        return StorageStatus(
            data_dir=str(self.db.data_dir), disk_total_bytes=disk.total, disk_free_bytes=disk.free,
            categories=StorageCategories(**{
                name: StorageCategory(
                    label=label, bytes=usage[name].bytes, file_count=usage[name].file_count,
                    cleanable=name != "projects",
                )
                for name, label in _LABELS.items()
            }),
        )

    def clear(self, targets: list[StorageTarget]) -> StorageClearResult:
        usage = {name: _Usage() for name in targets}
        self._collect(usage, clear=True)
        return StorageClearResult(freed_bytes=sum(value.bytes for value in usage.values()), storage=self.status())
