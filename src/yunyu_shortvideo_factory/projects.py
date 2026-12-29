from __future__ import annotations

import json
import os
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from .paths import (
    DEFAULT_SHARED_LIBRARY_ROOT,
    FINISHED_VIDEO_DIR,
    LIBRARY_ROOT,
    MUSIC_LIBRARY_DIR,
    OUTPUT_DIR,
    PROJECTS_PATH,
    ROOT,
    VIDEO_LIBRARY_DIR,
)


_LOCK = threading.RLock()
PROJECT_STORE_VERSION = 2
PROJECT_SUBDIRS = {
    "video_library_dir": "素材库",
    "music_library_dir": "音乐库",
    "output_dir": "生成记录和试听",
    "finished_video_dir": "成片库",
}


@dataclass(frozen=True)
class ProjectPaths:
    project_id: str
    name: str
    library_root: Path
    video_library_dir: Path
    music_library_dir: Path
    output_dir: Path
    finished_video_dir: Path

    def to_public_dict(self) -> dict[str, str]:
        return {
            "project_id": self.project_id,
            "name": self.name,
            "library_root": str(self.library_root),
            "video_library_dir": str(self.video_library_dir),
            "music_library_dir": str(self.music_library_dir),
            "output_dir": str(self.output_dir),
            "finished_video_dir": str(self.finished_video_dir),
        }


def projects_path() -> Path:
    override = os.getenv("YUNYU_PROJECTS_PATH", "").strip()
    return Path(override) if override else PROJECTS_PATH


def list_projects() -> dict[str, Any]:
    with _LOCK:
        store = _load_store()
        store = _normalize_store(store)
        _save_store(store)
        active_id = str(store.get("active_project_id") or "")
        active = _project_by_id(store, active_id) or store["projects"][0]
        paths = project_paths(active["id"])
        return {
            "active_project_id": active["id"],
            "active_project": _public_project(active),
            "projects": [_public_project(project) for project in store["projects"]],
            "paths": paths.to_public_dict(),
        }


def set_active_project(project_id: str) -> dict[str, Any]:
    project_id = sanitize_project_id(project_id)
    with _LOCK:
        store = _normalize_store(_load_store())
        project = _project_by_id(store, project_id)
        if not project:
            raise ValueError("项目不存在")
        store["active_project_id"] = project["id"]
        _save_store(store)
        ensure_project_dirs(project["id"])
    return list_projects()


def create_project(name: str, library_root: str = "") -> dict[str, Any]:
    clean_name = sanitize_project_name(name)
    if not clean_name:
        raise ValueError("项目名称不能为空")
    with _LOCK:
        store = _normalize_store(_load_store())
        if any(str(project.get("name") or "").casefold() == clean_name.casefold() for project in store["projects"]):
            raise ValueError("这个项目名称已经存在")
        project_id = _unique_project_id(store, slugify_project_id(clean_name))
        requested_root = str(library_root or "").strip()
        root = Path(requested_root) if requested_root else _safe_project_root(clean_name)
        if requested_root and not _is_allowed_project_root(root):
            raise ValueError("项目资料库必须位于 YUNYU_LIBRARY_ROOT 目录内。")
        project = {"id": project_id, "name": clean_name, "library_root": str(root)}
        store["projects"].append(project)
        store["removed_project_ids"] = [
            item for item in store.get("removed_project_ids", []) if item != project_id
        ]
        _save_store(store)
        ensure_project_dirs(project_id)
        return {"project": _public_project(project), "projects": list_projects()}


def rename_project(project_id: str, name: str) -> dict[str, Any]:
    project_id = sanitize_project_id(project_id)
    clean_name = sanitize_project_name(name)
    if not project_id:
        raise ValueError("项目不存在")
    if not clean_name:
        raise ValueError("项目名称不能为空")
    with _LOCK:
        store = _normalize_store(_load_store())
        project = _project_by_id(store, project_id)
        if not project:
            raise ValueError("项目不存在")
        if any(
            item["id"] != project_id and item["name"].casefold() == clean_name.casefold()
            for item in store["projects"]
        ):
            raise ValueError("这个项目名称已经存在")
        project["name"] = clean_name
        _save_store(store)
    return {"project": _public_project(project), "projects": list_projects()}


def delete_project(project_id: str) -> dict[str, Any]:
    project_id = sanitize_project_id(project_id)
    if not project_id:
        raise ValueError("项目不存在")
    with _LOCK:
        store = _normalize_store(_load_store())
        project = _project_by_id(store, project_id)
        if not project:
            raise ValueError("项目不存在")
        remaining = [item for item in store["projects"] if item["id"] != project_id]
        if not remaining:
            raise ValueError("至少需要保留一个商家项目")
        removed = {
            item
            for item in store.get("removed_project_ids", [])
            if isinstance(item, str) and sanitize_project_id(item)
        }
        removed.add(project_id)
        store["projects"] = remaining
        store["removed_project_ids"] = sorted(removed)
        if str(store.get("active_project_id") or "") == project_id:
            store["active_project_id"] = remaining[0]["id"]
        _save_store(store)
    return {"deleted_project": _public_project(project), "projects": list_projects()}


def project_name(project_id: str) -> str:
    project_id = sanitize_project_id(project_id)
    with _LOCK:
        project = _project_by_id(_normalize_store(_load_store(), save=False), project_id)
    return str((project or {}).get("name") or "")


def active_project_id() -> str:
    return str(list_projects().get("active_project_id") or "")


def registered_project_ids() -> set[str]:
    """Return project ids that have an explicit library mapping."""
    return {
        str(project.get("id") or "")
        for project in list_projects().get("projects", [])
        if isinstance(project, dict) and str(project.get("id") or "").strip()
    }


def project_paths(project_id: str = "") -> ProjectPaths:
    with _LOCK:
        store = _normalize_store(_load_store(), save=False)
        project = _project_by_id(store, sanitize_project_id(project_id)) if project_id else None
        if not project:
            project = _project_by_id(store, str(store.get("active_project_id") or "")) or store["projects"][0]
        root = Path(str(project.get("library_root") or ""))
        # Treat the persisted project file as untrusted input on every lookup.
        # resolve() also detects an existing symlink that escapes the library.
        if not _is_allowed_project_root(root):
            root = _safe_project_root(str(project.get("name") or "默认项目"))
        if root == ROOT and str(project.get("id") or "") == "yunyu":
            return ProjectPaths(
                project_id=str(project.get("id") or "yunyu"),
                name=str(project.get("name") or "云屿摄影"),
                library_root=root,
                video_library_dir=VIDEO_LIBRARY_DIR,
                music_library_dir=MUSIC_LIBRARY_DIR,
                output_dir=OUTPUT_DIR,
                finished_video_dir=FINISHED_VIDEO_DIR,
            )
        return ProjectPaths(
            project_id=str(project.get("id") or "default"),
            name=str(project.get("name") or "默认项目"),
            library_root=root,
            video_library_dir=root / PROJECT_SUBDIRS["video_library_dir"],
            music_library_dir=root / PROJECT_SUBDIRS["music_library_dir"],
            output_dir=root / PROJECT_SUBDIRS["output_dir"],
            finished_video_dir=root / PROJECT_SUBDIRS["finished_video_dir"],
        )


def ensure_project_dirs(project_id: str = "") -> ProjectPaths:
    paths = project_paths(project_id)
    if not _is_allowed_project_root(paths.library_root):
        raise ValueError("项目资料库必须位于 YUNYU_LIBRARY_ROOT 目录内。")
    for path in (
        paths.library_root,
        paths.video_library_dir,
        paths.music_library_dir,
        paths.output_dir,
        paths.finished_video_dir,
    ):
        path.mkdir(parents=True, exist_ok=True)
    return paths


def sanitize_project_id(value: str) -> str:
    raw = str(value or "").strip().lower()
    safe = re.sub(r"[^a-z0-9_-]+", "-", raw).strip("-")
    return safe[:40]


def sanitize_project_name(value: str) -> str:
    return re.sub(r'[\\/:*?"<>|]+', "", str(value or "").strip())[:40]


def slugify_project_id(name: str) -> str:
    mapping = {
        "云屿摄影": "yunyu",
        "比巴客": "bibake",
    }
    if name in mapping:
        return mapping[name]
    ascii_part = re.sub(r"[^a-zA-Z0-9]+", "-", name).strip("-").lower()
    return ascii_part or f"project-{abs(hash(name)) % 100000}"


def _load_store() -> dict[str, Any]:
    path = projects_path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        data = {}
    return data if isinstance(data, dict) else {}


def _save_store(store: dict[str, Any]) -> None:
    path = projects_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{uuid4().hex}.tmp")
    try:
        tmp.write_text(json.dumps(store, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _normalize_store(store: dict[str, Any], save: bool = True) -> dict[str, Any]:
    projects = store.get("projects")
    if not isinstance(projects, list):
        projects = []
    normalized: list[dict[str, str]] = []
    for project in projects:
        if not isinstance(project, dict):
            continue
        name = sanitize_project_name(str(project.get("name") or ""))
        project_id = sanitize_project_id(str(project.get("id") or slugify_project_id(name)))
        root = str(project.get("library_root") or "").strip()
        if not name or not project_id or not root:
            continue
        if any(item["id"] == project_id for item in normalized):
            continue
        normalized.append({"id": project_id, "name": name, "library_root": root})

    removed_project_ids: list[str] = []
    for value in store.get("removed_project_ids", []) if isinstance(store.get("removed_project_ids"), list) else []:
        project_id = sanitize_project_id(str(value or ""))
        if project_id and project_id not in removed_project_ids:
            removed_project_ids.append(project_id)

    defaults = _default_projects()
    for project in reversed(defaults):
        if project["id"] not in removed_project_ids and not any(item["id"] == project["id"] for item in normalized):
            normalized.insert(0, project)
    if not normalized:
        fallback = defaults[0]
        normalized.append(fallback)
        removed_project_ids = [item for item in removed_project_ids if item != fallback["id"]]
    normalized = _sync_default_project_roots(normalized, defaults)
    # Older configuration files may contain arbitrary paths. Preserve the
    # project identity while moving only the unsafe path to its safe default.
    for project in normalized:
        candidate = Path(project["library_root"])
        if not _is_allowed_project_root(candidate):
            project["library_root"] = str(_safe_project_root(project["name"]))

    active = sanitize_project_id(str(store.get("active_project_id") or "")) or defaults[0]["id"]
    if not any(project["id"] == active for project in normalized):
        active = normalized[0]["id"]
    result = {
        "version": PROJECT_STORE_VERSION,
        "active_project_id": active,
        "projects": normalized,
        "removed_project_ids": sorted(removed_project_ids),
    }
    if save:
        _save_store(result)
    return result


def _default_projects() -> list[dict[str, str]]:
    projects_root = _projects_root()
    return [
        {"id": "yunyu", "name": "云屿摄影", "library_root": str(projects_root / "云屿摄影")},
        {"id": "bibake", "name": "比巴客", "library_root": str(projects_root / "比巴客")},
    ]


def _default_library_root() -> Path:
    explicit = os.getenv("YUNYU_LIBRARY_ROOT", "").strip()
    if explicit:
        return Path(explicit)
    if LIBRARY_ROOT != ROOT:
        return LIBRARY_ROOT
    if os.getenv("YUNYU_USE_DEFAULT_SHARED_LIBRARY", "").strip().lower() in {"1", "true", "yes", "on"}:
        return Path(DEFAULT_SHARED_LIBRARY_ROOT)
    return ROOT


def _default_child_project_root(name: str) -> Path:
    return _projects_root() / sanitize_project_name(name)


def _safe_project_root(name: str) -> Path:
    candidate = _default_child_project_root(name)
    if _is_allowed_project_root(candidate):
        return candidate
    # A symlinked project directory can itself escape the allowed root. Fall
    # back to the resolved library root, which remains a safe containment
    # boundary and can still host the standard project subdirectories.
    base = _default_library_root()
    if _is_allowed_project_root(base):
        return base
    raise ValueError("YUNYU_LIBRARY_ROOT 不是有效的项目资料库边界。")


def _projects_root() -> Path:
    return _default_library_root() / "项目"


def _is_allowed_project_root(root: Path) -> bool:
    if not root.is_absolute():
        return False
    try:
        base = _default_library_root().resolve(strict=False)
        candidate = root.resolve(strict=False)
        candidate.relative_to(base)
        return True
    except (OSError, RuntimeError, ValueError):
        return False


def _sync_default_project_roots(
    projects: list[dict[str, str]],
    defaults: list[dict[str, str]],
) -> list[dict[str, str]]:
    default_by_id = {project["id"]: project for project in defaults}
    synced: list[dict[str, str]] = []
    for project in projects:
        default = default_by_id.get(project["id"])
        if default and _uses_legacy_default_root(project["id"], project.get("library_root", "")):
            project = {**project, "library_root": default["library_root"]}
        synced.append(project)
    return synced


def _uses_legacy_default_root(project_id: str, library_root: str) -> bool:
    current = Path(str(library_root or ""))
    base = _default_library_root()
    shared = Path(DEFAULT_SHARED_LIBRARY_ROOT)
    if project_id == "yunyu":
        return current in {
            ROOT,
            base,
            shared,
            ROOT / "项目" / "云屿摄影",
            base / "项目" / "云屿摄影",
            shared / "项目" / "云屿摄影",
        }
    if project_id == "bibake":
        return current in {
            ROOT / "项目" / "比巴客",
            base / "项目" / "比巴客",
            shared / "项目" / "比巴客",
        }
    return False


def _project_by_id(store: dict[str, Any], project_id: str) -> dict[str, str] | None:
    for project in store.get("projects", []):
        if str(project.get("id") or "") == project_id:
            return project
    return None


def _public_project(project: dict[str, str]) -> dict[str, str]:
    paths = project_paths(str(project.get("id") or ""))
    return {
        "id": str(project.get("id") or ""),
        "name": str(project.get("name") or ""),
        "library_root": str(paths.library_root),
        "video_library_dir": str(paths.video_library_dir),
        "music_library_dir": str(paths.music_library_dir),
        "output_dir": str(paths.output_dir),
        "finished_video_dir": str(paths.finished_video_dir),
    }


def _unique_project_id(store: dict[str, Any], base: str) -> str:
    base = sanitize_project_id(base) or "project"
    used = {str(project.get("id") or "") for project in store.get("projects", [])}
    if base not in used:
        return base
    for index in range(2, 1000):
        candidate = f"{base}-{index}"
        if candidate not in used:
            return candidate
    raise ValueError("项目数量过多，无法生成新的项目 ID")
