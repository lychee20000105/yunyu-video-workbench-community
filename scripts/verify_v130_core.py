from __future__ import annotations

import json
import os
import tempfile
import time
import gc
from pathlib import Path

from yunyu_shortvideo_factory.agent_data import normalize_uploaded_rows
from yunyu_shortvideo_factory.agent_runtime import build_system_prompt
from yunyu_shortvideo_factory.agent_store import AgentStore, SCHEMA_VERSION
from yunyu_shortvideo_factory.production_runtime import ProductionRuntime
from yunyu_shortvideo_factory import publishing, templates


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="yunyu-v130-") as raw_root:
        root = Path(raw_root)
        store = AgentStore(root / "agent.db")
        operating_account = store.create_account("employee-a", {"project_id": "project-a", "name": "测试运营账号", "platform": "douyin"})
        intake_fields = {
            "identity": ("business", "offer"),
            "positioning": ("positioning", "style"),
            "audience": ("audience", "conversion_path"),
            "history": ("history", "baseline"),
            "benchmarks": ("benchmarks", "constraints"),
        }
        for index, (section, fields) in enumerate(intake_fields.items(), start=1):
            operating_account = store.save_account_intake(
                operating_account["id"],
                "employee-a",
                {"payload": {section: {field: f"核心回归-{index}-{field}" for field in fields}}},
            )
        operating_account_id = operating_account["id"]

        saved = store.save_workflow_draft("employee-a", "project-a", {"script": "A", "active_step": "voice"}, operating_account_id)
        check(saved["draft"]["script"] == "A", "workflow draft did not persist")
        check(store.get_workflow_draft("employee-b", "project-a", operating_account_id)["draft"] == {}, "draft crossed account boundary")
        check(store.get_workflow_draft("employee-a", "project-b", operating_account_id)["draft"] == {}, "draft crossed project boundary")

        phases: list[str] = []
        runtime = ProductionRuntime(store)

        def worker(_run: dict, emit) -> dict:
            for phase in ("voice", "timeline", "materials", "rendering"):
                phases.append(phase)
                emit(phase, phase, None)
            return {"download_url": "/api/download/demo.mp4"}

        run = runtime.start_run("employee-a", "project-a", "video", {"script": "demo"}, worker, account_id=operating_account_id)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            current = store.get_production_run(run["id"], "employee-a", operating_account_id)
            if current["status"] in {"completed", "failed"}:
                break
            time.sleep(0.02)
        check(current["status"] == "completed", f"production runtime failed: {current}")
        check(phases == ["voice", "timeline", "materials", "rendering"], "production phases are incomplete")
        events = store.list_production_events(run["id"], "employee-a", account_id=operating_account_id)
        check(events[-1]["event_type"] == "run.completed", "terminal production event missing")
        while run["id"] in runtime._threads and time.monotonic() < deadline:
            time.sleep(0.01)
        try:
            store.get_production_run(run["id"], "employee-b", operating_account_id)
        except ValueError:
            pass
        else:
            raise AssertionError("production run crossed account boundary")

        csv_data = "平台,标题,发布日期,播放量,点赞,成交\n抖音,门店探访,2026-07-10,1200,45,2\n".encode("utf-8")
        rows = normalize_uploaded_rows("sample.csv", csv_data)
        imported = store.import_content_rows("employee-a", rows, "sample.csv", "project-a", operating_account_id)
        check(imported["created"] == 1, "content import did not create a record")
        content_id = imported["content_ids"][0]
        detail = store.get_content_item_detail(content_id, "employee-a", operating_account_id)
        check(detail["platform"] == "douyin", "platform normalization failed")
        check(detail["metrics"][0]["metrics"]["views"] == 1200.0, "imported metrics are incorrect")
        updated = store.update_content_item(content_id, "employee-a", {"title": "更新后的标题"}, operating_account_id)
        check(updated["title"] == "更新后的标题", "content update failed")

        template_context = {
            "selected_template": {
                "id": "copy-test",
                "name": "本地商家口播",
                "prompt": "从真实到店场景开场。",
                "example": "先拍门头，再拍产品细节。",
            },
            "memories": [],
            "knowledge": [],
            "calibration": {},
        }
        prompt = build_system_prompt("write", template_context, {}, {})
        check("本地商家口播" in prompt and "从真实到店场景开场" in prompt, "copy template was not injected")

        templates.TEMPLATE_STORE_PATH = root / "templates.json"
        templates.TEMPLATE_ASSET_DIR = root / "template-assets"
        templates.BUILTIN_TEMPLATE_ASSET_DIR = root / "builtin-previews"
        templates.BUILTIN_TEMPLATE_ASSET_DIR.mkdir(parents=True)
        (templates.BUILTIN_TEMPLATE_ASSET_DIR / "editing-fast-talk.mp4").write_bytes(b"preview")
        context = {"sub": "employee-a", "username": "employee-a", "role": "user"}
        builtins = templates.list_templates(context, "editing")
        fast = next(item for item in builtins if item["id"] == "editing-fast-talk")
        for field in ("tags", "can_edit", "can_delete", "has_preview", "preview_url", "payload"):
            check(field in fast, f"template contract is missing {field}")
        check(fast["has_preview"] is True, "built-in template preview was not resolved")
        mine = templates.create_template(
            {"type": "copy", "name": "我的模板", "payload": {"prompt": "只写可验证事实", "example": "示例"}},
            context,
        )
        check(mine["can_edit"] and mine["can_delete"], "owned template permissions are wrong")
        try:
            templates.delete_template(mine["id"], "删除", context)
        except ValueError:
            pass
        else:
            raise AssertionError("template deletion bypassed confirmation text")
        templates.delete_template(mine["id"], "永久删除", context)

        os.environ["YUNYU_PUBLISHING_PATH"] = str(root / "publishing.json")
        account = publishing.save_account({"project_id": "project-a", "platform": "douyin", "name": "测试账号"}, context, False, operating_account_id)
        post = publishing.save_post(
            {"title": "待发布", "platforms": ["douyin"], "account_ids": [account["id"]]},
            "project-a",
            context,
            False,
            operating_account_id,
        )
        clone = publishing.clone_post(post["id"], context, False, operating_account_id)
        check(clone["status"] == "draft" and clone["id"] != post["id"], "post clone failed")
        archived = publishing.archive_post(post["id"], True, context, False, operating_account_id)
        check(archived["archived"] is True, "post archive failed")
        active = publishing.list_publishing("project-a", context, operating_account_id=operating_account_id)
        check(all(item["id"] != post["id"] for item in active["posts"]), "archived post leaked into active list")

        connection = store._connect()
        try:
            schema_version = connection.execute(
                "SELECT value FROM schema_meta WHERE key='schema_version'"
            ).fetchone()[0]
        finally:
            connection.close()
        check(schema_version == str(SCHEMA_VERSION), "database schema version is stale")

        del connection, current, events, runtime, store
        gc.collect()
        time.sleep(0.1)

    print(json.dumps({"ok": True, "checks": 24}, ensure_ascii=False))


if __name__ == "__main__":
    main()
