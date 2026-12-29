"""File-backed review projects, version snapshots and audit summaries."""

from __future__ import annotations

import difflib
import json
import os
import time
from pathlib import Path
from uuid import uuid4


def _atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _load(path: Path, fallback: dict) -> dict:
    if not path.is_file():
        return fallback
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return fallback
    return value if isinstance(value, dict) else fallback


class DraftReviewStore:
    def __init__(self, drafts_root: Path) -> None:
        self.drafts_root = Path(drafts_root)

    def draft_dir(self, draft_id: str) -> Path | None:
        clean = "".join(ch for ch in str(draft_id or "") if ch.isalnum() or ch in {"-", "_"})
        if not clean or clean != str(draft_id or ""):
            return None
        target = (self.drafts_root / clean).resolve(strict=False)
        try:
            target.relative_to(self.drafts_root.resolve(strict=False))
        except ValueError:
            return None
        return target if target.is_dir() else None

    def project_path(self, draft_id: str) -> Path:
        return self.drafts_root / draft_id / "review_project.json"

    def versions_dir(self, draft_id: str) -> Path:
        path = self.drafts_root / draft_id / "versions"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def get_project(self, draft_id: str) -> dict:
        target = self.draft_dir(draft_id)
        if not target:
            return {}
        plan = _load(target / "draft_plan.json", {})
        manifest = _load(target / "draft_manifest.json", {})
        project = _load(self.project_path(draft_id), {})
        project.setdefault("draft_id", draft_id)
        project.setdefault("name", manifest.get("name") or plan.get("name") or draft_id)
        project.setdefault("created_at", manifest.get("created_at") or "")
        project.setdefault("status", "draft")
        project.setdefault("tags", [])
        project.setdefault("notes", "")
        project.setdefault("checklist", {
            "facts_checked": False,
            "names_checked": False,
            "client_approved": False,
            "audio_checked": False,
            "publish_ready": False,
        })
        project["versions"] = self.list_versions(draft_id)
        project["manifest"] = manifest
        project["plan"] = plan
        return project

    def save_project(self, draft_id: str, updates: dict, *, label: str = "") -> dict:
        target = self.draft_dir(draft_id)
        if not target:
            raise ValueError("草稿不存在")
        project = self.get_project(draft_id)
        allowed = {"name", "status", "tags", "notes", "checklist"}
        for key in allowed:
            if key in updates:
                project[key] = updates[key]
        if str(project.get("status") or "") not in {"draft", "review", "approved", "published", "archived"}:
            project["status"] = "review"
        project["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        project.pop("manifest", None)
        project.pop("plan", None)
        project.pop("versions", None)
        _atomic_json(self.project_path(draft_id), project)
        if label:
            self.snapshot(draft_id, label)
        return self.get_project(draft_id)

    def snapshot(self, draft_id: str, label: str = "自动保存") -> dict:
        target = self.draft_dir(draft_id)
        if not target:
            raise ValueError("草稿不存在")
        versions = self.versions_dir(draft_id)
        existing = sorted(versions.glob("v*.json"))
        version = len(existing) + 1
        plan = _load(target / "draft_plan.json", {})
        snapshot = {
            "version": version,
            "label": str(label or "版本")[:120],
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "plan": plan,
            "manifest": _load(target / "draft_manifest.json", {}),
            "subtitles": plan.get("subtitles", []),
        }
        _atomic_json(versions / f"v{version:04d}.json", snapshot)
        for old in existing[:-29]:
            old.unlink(missing_ok=True)
        return snapshot

    def list_versions(self, draft_id: str) -> list[dict]:
        if not self.draft_dir(draft_id):
            return []
        rows = []
        for path in sorted(self.versions_dir(draft_id).glob("v*.json"), reverse=True):
            data = _load(path, {})
            rows.append({
                "version": int(data.get("version") or 0),
                "label": data.get("label", path.stem),
                "created_at": data.get("created_at", ""),
                "path": path.name,
            })
        return rows

    def restore(self, draft_id: str, version: int) -> dict:
        target = self.draft_dir(draft_id)
        if not target:
            raise ValueError("草稿不存在")
        path = self.versions_dir(draft_id) / f"v{int(version):04d}.json"
        data = _load(path, {})
        if not data:
            raise ValueError("版本不存在")
        plan = data.get("plan") if isinstance(data.get("plan"), dict) else {}
        if not plan:
            raise ValueError("版本缺少编辑计划")
        current = _load(target / "draft_plan.json", {})
        if current:
            self.snapshot(draft_id, f"恢复前备份 v{int(version)}")
        _atomic_json(target / "draft_plan.json", plan)
        manifest = plan.get("manifest") if isinstance(plan.get("manifest"), dict) else data.get("manifest")
        if manifest:
            _atomic_json(target / "draft_manifest.json", manifest)
        return {"ok": True, "draft_id": draft_id, "restored_version": int(version), "plan": plan}

    def diff(self, draft_id: str, left: int, right: int) -> dict:
        left_data = _load(self.versions_dir(draft_id) / f"v{int(left):04d}.json", {})
        right_data = _load(self.versions_dir(draft_id) / f"v{int(right):04d}.json", {})
        if not left_data or not right_data:
            raise ValueError("版本不存在")
        left_lines = [str(item.get("text") or "") for item in left_data.get("subtitles", [])]
        right_lines = [str(item.get("text") or "") for item in right_data.get("subtitles", [])]
        changed = []
        matcher = difflib.SequenceMatcher(a=left_lines, b=right_lines)
        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag == "equal":
                continue
            changed.append({"op": tag, "left": left_lines[i1:i2], "right": right_lines[j1:j2]})
        left_segments = left_data.get("plan", {}).get("video_clips", [])
        right_segments = right_data.get("plan", {}).get("video_clips", [])
        return {
            "left": left,
            "right": right,
            "subtitle_changes": changed,
            "segment_count": {"left": len(left_segments), "right": len(right_segments)},
            "duration": {"left": left_data.get("plan", {}).get("duration"), "right": right_data.get("plan", {}).get("duration")},
        }
