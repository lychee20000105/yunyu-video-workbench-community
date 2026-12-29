"""Session-relative filesystem access and macOS Trash integration."""

from __future__ import annotations

import ctypes
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
import fcntl
from functools import lru_cache
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
from uuid import uuid4

from .indexer import ignored_directory, ignored_file
from .processes import tool_environment


QUARANTINE = "_待清理回收站"
DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_ENTRY_FLAGS = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
_NETWORK_TYPES = {"smbfs", "nfs", "nfs4", "afpfs", "webdav", "cifs"}
_DF_LINE = re.compile(r"^(.*?)\s+\d+\s+\d+\s+-?\d+\s+\d+%\s+(.*)$")


def volume_info(path: Path) -> dict:
    fs_type = "unknown"
    local = False
    trash_supported = False
    try:
        df = subprocess.check_output(
            ["/bin/df", "-P", str(path)], env=tool_environment(), text=True, errors="replace", timeout=2.0,
            stderr=subprocess.DEVNULL,
        )
        mounts = subprocess.check_output(
            ["/sbin/mount"], env=tool_environment(), text=True, errors="replace", timeout=2.0, stderr=subprocess.DEVNULL,
        )
        device, mount_point = next(
            match.groups() for line in df.splitlines() if (match := _DF_LINE.fullmatch(line))
        )
        for mount in mounts.splitlines():
            source, _, remainder = mount.partition(" on ")
            point, _, flags = remainder.rpartition(" (")
            if source != device or point != mount_point or not flags.endswith(")"):
                continue
            fs_type, *options = [part.strip().lower() for part in flags[:-1].split(",")]
            local = "local" in options and fs_type not in _NETWORK_TYPES
            trash_supported = sys.platform == "darwin" and local and "read-only" not in options
            break
    except (OSError, subprocess.SubprocessError, StopIteration):
        pass
    return {
        "fs_type": fs_type,
        "is_local": local,
        "trash_supported": trash_supported,
        "recommended_delete_mode": "macos_trash" if trash_supported else "quarantine",
    }


def relative_parts(rel_path: str, *, allow_root: bool = False) -> tuple[str, ...]:
    if not rel_path and allow_root:
        return ()
    parts = tuple(rel_path.split("/"))
    if (
        "\0" in rel_path or any(part in {"", ".", ".."} for part in parts)
        or any(ignored_directory(part) for part in parts)
    ):
        raise ValueError("会话相对路径无效。")
    return parts


def _check_device(descriptor: int, device: int) -> os.stat_result:
    info = os.fstat(descriptor)
    if info.st_dev != device:
        raise ValueError("目标与挂载根目录不在同一卷。")
    return info


def descriptor_path(descriptor: int) -> Path | None:
    if hasattr(fcntl, "F_GETPATH"):
        try:
            raw = fcntl.fcntl(descriptor, fcntl.F_GETPATH, bytes(1024)).partition(b"\0")[0]
            if raw:
                return Path(os.fsdecode(raw))
        except OSError:
            pass
    return None


@contextmanager
def root_descriptor(path: Path, identity: tuple[int, int] | None = None) -> Iterator[int]:
    try:
        if path.resolve(strict=True) != path:
            raise FileNotFoundError(path)
        descriptor = os.open(path, DIRECTORY_FLAGS)
    except (OSError, RuntimeError) as error:
        raise FileNotFoundError("素材目录已不可用，请重建分拣会话。") from error
    try:
        info = os.fstat(descriptor)
        if identity is not None and (info.st_dev, info.st_ino) != identity:
            raise FileNotFoundError("素材目录已更换或重新挂载，请重建分拣会话。")
        yield descriptor
    finally:
        os.close(descriptor)


@contextmanager
def _walk_directories(
    start: int, parts: tuple[str, ...], *, create: bool = False, same_device: bool = False,
) -> Iterator[int]:
    device = os.fstat(start).st_dev
    descriptor = os.dup(start)
    try:
        for part in parts:
            if create:
                try:
                    os.mkdir(part, dir_fd=descriptor, mode=0o700)
                except FileExistsError:
                    pass
            try:
                child = os.open(part, DIRECTORY_FLAGS, dir_fd=descriptor)
            except FileNotFoundError:
                raise
            except OSError as error:
                raise ValueError("目标路径包含符号链接或不可访问的目录。") from error
            os.close(descriptor)
            descriptor = child
            if same_device:
                _check_device(descriptor, device)
        yield descriptor
    finally:
        os.close(descriptor)


@dataclass(frozen=True)
class OpenEntry:
    descriptor: int
    parent: int
    name: str
    info: os.stat_result

    def path_for_move(self, requested: Path, root: Path) -> Path:
        canonical = descriptor_path(self.descriptor) or requested
        if canonical != requested:
            # Compare the lexical path via the held descriptor to account for APFS case aliases.
            reported = canonical.parts
            suffix = requested.parts[len(root.parts):]
            if len(reported) != len(requested.parts):
                raise ValueError("目标已发生变化，请重试。")
            canonical = root.joinpath(*reported[-len(suffix):])
        current = requested.stat(follow_symlinks=False)
        anchored = os.stat(self.name, dir_fd=self.parent, follow_symlinks=False)
        identity = (self.info.st_dev, self.info.st_ino)
        if (
            identity != (current.st_dev, current.st_ino) or identity != (anchored.st_dev, anchored.st_ino)
            or requested.resolve(strict=True) != requested
        ):
            raise ValueError("目标已发生变化，请重试。")
        return canonical


@contextmanager
def open_entry(root: int, parts: tuple[str, ...], *, same_device: bool = False) -> Iterator[OpenEntry]:
    if not parts:
        yield OpenEntry(root, root, ".", os.fstat(root))
        return
    with _walk_directories(root, parts[:-1], same_device=same_device) as parent:
        # Inspect the entry type before opening it, including the final component.
        try:
            info = os.stat(parts[-1], dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            raise
        except OSError as error:
            raise ValueError("无法安全访问目标路径。") from error
        if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
            raise ValueError("目标必须是普通文件或目录，且不能是符号链接。")
        if stat.S_ISREG(info.st_mode) and ignored_file(parts[-1]):
            raise ValueError("会话相对路径无效。")
        flags = DIRECTORY_FLAGS if stat.S_ISDIR(info.st_mode) else _ENTRY_FLAGS
        try:
            descriptor = os.open(parts[-1], flags, dir_fd=parent)
        except FileNotFoundError:
            raise
        except OSError as error:
            raise ValueError("无法安全打开目标。") from error
        try:
            actual = _check_device(descriptor, os.fstat(root).st_dev) if same_device else os.fstat(descriptor)
            if (info.st_dev, info.st_ino) != (actual.st_dev, actual.st_ino):
                raise ValueError("目标已发生变化，请重试。")
            yield OpenEntry(descriptor, parent, parts[-1], actual)
        finally:
            os.close(descriptor)


def canonical_relative(
    root: int, parts: tuple[str, ...], *, allow_missing: bool = False,
) -> tuple[tuple[str, ...], str | None]:
    """Recover existing path spelling from macOS while preserving staged suffixes."""
    root_path = descriptor_path(root)
    depth = len(parts)
    while depth:
        try:
            with open_entry(root, parts[:depth]) as item:
                parent = descriptor_path(item.descriptor)
                canonical = parts[:depth]
                if root_path is not None and parent is not None and parent.is_relative_to(root_path):
                    canonical = parent.relative_to(root_path).parts
                kind = "dir" if stat.S_ISDIR(item.info.st_mode) else "file"
                if depth < len(parts) and kind != "dir":
                    raise ValueError("目标的上级路径不是目录。")
                return (*canonical, *parts[depth:]), kind if depth == len(parts) else None
        except FileNotFoundError:
            if not allow_missing:
                raise
            depth -= 1
    return parts, None


def move_to_quarantine(
    root: int, root_path: Path, parts: tuple[str, ...], source: OpenEntry, *, local: bool,
) -> Path:
    base = (QUARANTINE, date.today().isoformat(), *parts[:-1])
    directory = root_path.joinpath(*base)
    with _walk_directories(root, base, create=True, same_device=True) as destination:
        candidate = parts[-1]
        original = Path(candidate)
        is_directory = stat.S_ISDIR(source.info.st_mode)
        while True:
            try:
                if not local:
                    # Some remote filesystems cannot rename a directory over an empty reservation.
                    try:
                        os.stat(candidate, dir_fd=destination, follow_symlinks=False)
                    except FileNotFoundError:
                        reservation = None
                        break
                    raise FileExistsError(candidate)
                elif is_directory:
                    os.mkdir(candidate, mode=0o700, dir_fd=destination)
                    reservation = os.stat(candidate, dir_fd=destination, follow_symlinks=False)
                else:
                    reserved = os.open(
                        candidate, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=destination,
                    )
                    try:
                        reservation = os.fstat(reserved)
                    finally:
                        os.close(reserved)
                break
            except FileExistsError:
                suffix = original.suffix if not is_directory and len(os.fsencode(original.suffix)) <= 16 else ""
                stem = original.stem if suffix else original.name
                candidate = f"{stem[:50]}-{uuid4().hex[:8]}{suffix}"

        def reserved_here() -> bool:
            try:
                current = os.stat(candidate, dir_fd=destination, follow_symlinks=False)
            except FileNotFoundError:
                return reservation is None
            return reservation is not None and os.path.samestat(reservation, current)

        try:
            source.path_for_move(root_path.joinpath(*parts), root_path)
            if (
                directory.resolve(strict=True) != directory
                or not os.path.samestat(os.fstat(destination), directory.stat(follow_symlinks=False))
                or not reserved_here()
            ):
                raise ValueError("隔离回收站在操作期间发生变化，请重试。")
            os.rename(source.name, candidate, src_dir_fd=source.parent, dst_dir_fd=destination)
        except BaseException:
            try:
                if reservation is not None and reserved_here():
                    remove = os.rmdir if is_directory else os.unlink
                    remove(candidate, dir_fd=destination)
            except OSError:
                pass
            raise
    return directory / candidate


@lru_cache(maxsize=1)
def _foundation():
    if sys.platform != "darwin":
        raise RuntimeError("当前系统不支持 macOS 废纸篓。")
    ctypes.CDLL("/System/Library/Frameworks/Foundation.framework/Foundation")
    objc = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
    objc.objc_getClass.argtypes = [ctypes.c_char_p]
    objc.objc_getClass.restype = ctypes.c_void_p
    objc.sel_registerName.argtypes = [ctypes.c_char_p]
    objc.sel_registerName.restype = ctypes.c_void_p
    address = ctypes.cast(objc.objc_msgSend, ctypes.c_void_p).value
    return objc, address


def move_to_macos_trash(path: Path, *, is_directory: bool) -> Path | None:
    objc, address = _foundation()
    pointer = ctypes.c_void_p
    selector = objc.sel_registerName
    # An exact prototype for each selector keeps fixed ARM64 arguments in registers.
    send_object = ctypes.CFUNCTYPE(pointer, pointer, pointer)(address)
    send_void = ctypes.CFUNCTYPE(None, pointer, pointer)(address)
    send_string = ctypes.CFUNCTYPE(ctypes.c_char_p, pointer, pointer)(address)
    file_url = ctypes.CFUNCTYPE(
        pointer, pointer, pointer, ctypes.c_char_p, ctypes.c_bool, pointer,
    )(address)
    out_pointer = ctypes.POINTER(pointer)
    trash = ctypes.CFUNCTYPE(ctypes.c_bool, pointer, pointer, pointer, out_pointer, out_pointer)(address)
    pool = send_object(objc.objc_getClass(b"NSAutoreleasePool"), selector(b"new"))
    try:
        url = file_url(
            objc.objc_getClass(b"NSURL"),
            selector(b"fileURLWithFileSystemRepresentation:isDirectory:relativeToURL:"),
            os.fsencode(path), is_directory, None,
        )
        manager = send_object(objc.objc_getClass(b"NSFileManager"), selector(b"defaultManager"))
        result, error = pointer(), pointer()
        if not url or not manager or not trash(
            manager, selector(b"trashItemAtURL:resultingItemURL:error:"),
            url, ctypes.byref(result), ctypes.byref(error),
        ):
            description = send_object(error, selector(b"localizedDescription")) if error else None
            detail = send_string(description, selector(b"UTF8String")) if description else None
            raise OSError(detail.decode("utf-8", errors="replace") if detail else "无法移动到 macOS 废纸篓。")
        destination = send_string(result, selector(b"fileSystemRepresentation")) if result else None
        return Path(os.fsdecode(destination)) if destination else None
    finally:
        send_void(pool, selector(b"drain"))
