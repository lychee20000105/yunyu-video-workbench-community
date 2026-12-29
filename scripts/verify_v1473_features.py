"""Regression for 1.4.73 SSE, portable templates and verified media backups."""

from __future__ import annotations

import json
import os
import tempfile
import time
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from yunyu_shortvideo_factory import templates
from yunyu_shortvideo_factory.media_backup import create_media_backup, prune_media_backups, restore_media_backup, verify_media_backup
from yunyu_shortvideo_factory.shortvideo_jobs import ShortVideoJobStore


def verify_sse() -> dict:
    store = ShortVideoJobStore(limit=12)
    job = store.submit(
        "test",
        "SSE 回归",
        lambda report: report(50, "处理中") or {"ok": True},
        owner="owner",
        account_id="account",
    )
    current = None
    deadline = time.time() + 5
    while time.time() < deadline:
        current = store.get(job["id"], owner="owner", account_id="account")
        if current and current["status"] == "completed":
            break
        time.sleep(0.05)
    assert current and current["status"] == "completed", current
    events = store.events(job["id"], owner="owner", account_id="account")
    assert events[0]["event_type"] == "job.queued"
    assert events[-1]["event_type"] == "job.completed"
    resumed = store.events(job["id"], owner="owner", account_id="account", after=events[0]["sequence"])
    assert resumed and resumed[0]["sequence"] > events[0]["sequence"]
    assert store.get(job["id"], owner="other") is None
    assert store.get(job["id"], owner="owner", account_id="other") is None
    return {"events": len(events), "last_sequence": events[-1]["sequence"]}


def verify_templates(root: Path) -> dict:
    previous = (templates.TEMPLATE_STORE_PATH, templates.TEMPLATE_ASSET_DIR, templates.DATA_DIR)
    templates.TEMPLATE_STORE_PATH = root / "templates.json"
    templates.TEMPLATE_ASSET_DIR = root / "template_assets"
    templates.DATA_DIR = root
    context = {"sub": "employee-1", "username": "员工", "role": "user"}
    try:
        item = templates.create_template(
            {"type": "video", "name": "可移植模板", "tags": ["回归"], "payload": {"storyboard": ["开场", "产品"]}},
            context,
        )
        item = templates.attach_preview_media(item["id"], ".mp4", b"portable-preview", context)
        bundle = templates.export_template_bundle(item["id"], context)
        imported = templates.import_template_bundle(bundle, context)
        assert imported["imported"] == 1
        assert imported["templates"][0]["is_mine"]
        tampered = json.loads(json.dumps(bundle))
        tampered["templates"][0]["name"] = "被篡改"
        try:
            templates.import_template_bundle(tampered, context)
        except ValueError as exc:
            assert "完整性" in str(exc)
        else:
            raise AssertionError("tampered template bundle must be rejected")
        return {"exported": bundle["template_count"], "imported": imported["imported"]}
    finally:
        templates.TEMPLATE_STORE_PATH, templates.TEMPLATE_ASSET_DIR, templates.DATA_DIR = previous


def verify_backups(root: Path) -> dict:
    library = root / "library"
    library.mkdir()
    (library / "素材").mkdir()
    (library / "素材" / "画面.txt").write_text("backup-content", encoding="utf-8")
    old_backup = os.environ.get("YUNYU_BACKUP_DIR")
    os.environ["YUNYU_BACKUP_DIR"] = str(root / "backups")
    try:
        created = create_media_backup(library, label="regression")
        verified = verify_media_backup(library, created["archive"])
        assert verified["ok"] and verified["file_count"] == 1
        tampered_path = Path(created["path"]).with_name("tampered.zip")
        with zipfile.ZipFile(created["path"]) as source, zipfile.ZipFile(tampered_path, "w") as target:
            for name in source.namelist():
                data = source.read(name)
                if name == "素材/画面.txt":
                    data = bytes([data[0] ^ 0xFF]) + data[1:]
                target.writestr(name, data)
        tampered = verify_media_backup(library, tampered_path.name)
        assert tampered["ok"] is False and "素材/画面.txt" in tampered["invalid"]
        try:
            restore_media_backup(library, tampered_path.name)
        except ValueError as exc:
            assert "校验失败" in str(exc)
        else:
            raise AssertionError("tampered backup must not restore")
        (library / "素材" / "画面.txt").unlink()
        (library / "素材" / "新增.txt").write_text("new-content", encoding="utf-8")
        restored = restore_media_backup(library, created["archive"])
        assert restored["restored"] == 1
        assert (library / "素材" / "画面.txt").read_text(encoding="utf-8") == "backup-content"
        assert (library / "素材" / "新增.txt").is_file()
        with zipfile.ZipFile(created["path"]) as bundle:
            manifest = json.loads(bundle.read("media-backup-manifest.json").decode("utf-8"))
        assert manifest["format"] == "yunyu-media-backup"
        pruned = prune_media_backups(library, keep=1)
        assert pruned["ok"]
        return {"file_count": verified["file_count"], "restored": restored["restored"], "kept": pruned["kept"]}
    finally:
        if old_backup is None:
            os.environ.pop("YUNYU_BACKUP_DIR", None)
        else:
            os.environ["YUNYU_BACKUP_DIR"] = old_backup



def verify_http_sse() -> dict:
    from yunyu_shortvideo_factory.app import app

    client = TestClient(app)
    with client.stream("GET", "/api/shortvideo/jobs/missing/events") as response:
        assert response.status_code == 404
    return {"missing_job_status": 404}



def verify_scope_and_job_limits(root: Path) -> dict:
    library = root / "scoped-library"
    library.mkdir()
    old_backup = os.environ.get("YUNYU_BACKUP_DIR")
    os.environ["YUNYU_BACKUP_DIR"] = str(root / "scoped-backups")
    try:
        (library / "a.txt").write_text("a", encoding="utf-8")
        created = create_media_backup(library, label="scope", scope="project-a")
        try:
            verify_media_backup(library, created["archive"], scope="project-b")
        except ValueError as exc:
            assert "不属于" in str(exc)
        else:
            raise AssertionError("cross-project backup scope must be rejected")
        store = ShortVideoJobStore(limit=12)
        import threading
        gate = threading.Event()
        def slow(report):
            gate.wait(timeout=3)
            return {"ok": True}
        first = store.submit("busy", "one", slow, owner="same", account_id="a")
        second = store.submit("busy", "two", slow, owner="same", account_id="a")
        try:
            store.submit("busy", "three", slow, owner="same", account_id="a")
        except Exception as exc:
            assert "2 个" in str(exc)
        else:
            raise AssertionError("per-owner job limit must reject third task")
        gate.set()
        return {"scope_rejected": True, "job_limit_rejected": True, "jobs": [first["id"], second["id"]]}
    finally:
        if old_backup is None:
            os.environ.pop("YUNYU_BACKUP_DIR", None)
        else:
            os.environ["YUNYU_BACKUP_DIR"] = old_backup


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="yunyu-v1473-") as raw:
        root = Path(raw)
        result = {
            "sse": verify_sse(),
            "templates": verify_templates(root),
            "backups": verify_backups(root),
            "http_sse": verify_http_sse(),
            "scope_and_jobs": verify_scope_and_job_limits(root),
        }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print("OK: 1.4.73 feature regression passed")


if __name__ == "__main__":
    main()
