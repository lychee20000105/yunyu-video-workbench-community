from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path

from yunyu_shortvideo_factory.agent_store import AgentStore
from yunyu_shortvideo_factory.publishing import list_publishing, save_account, save_post
from yunyu_shortvideo_factory.production_runtime import ProductionRuntime


def complete_intake(store: AgentStore, account: dict, owner_id: str) -> dict:
    sections = {
        "identity": ("business", "offer"),
        "positioning": ("positioning", "style"),
        "audience": ("audience", "conversion_path"),
        "history": ("history", "baseline"),
        "benchmarks": ("benchmarks", "constraints"),
    }
    current = account
    for index, (section, fields) in enumerate(sections.items(), start=1):
        current = store.save_account_intake(
            account["id"],
            owner_id,
            {"payload": {section: {field: f"{account['name']}-{index}-{field}" for field in fields}}},
        )
    return current


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="yunyu-v140-", ignore_cleanup_errors=True) as raw_root:
        store = AgentStore(Path(raw_root) / "agent.db")
        owner = "employee-a"
        other_owner = "employee-b"
        merchant = store.create_account(owner, {"project_id": "merchant-a", "name": "比巴克主号", "platform": "douyin"})
        studio = store.create_account(owner, {"project_id": "studio", "name": "摄影小红书", "platform": "xiaohongshu"})
        skipped = store.save_account_intake(
            studio["id"],
            owner,
            {"completed_step": 5, "payload": {"benchmarks": {"value": "只填写最后一步"}}},
        )
        assert skipped["intake"]["status"] != "completed"
        assert skipped["intake"]["completed_step"] == 0
        partial = store.save_account_intake(
            studio["id"],
            owner,
            {"payload": {"identity": {"business": "只填写商家，没有产品"}}},
        )
        assert partial["intake"]["status"] != "completed"
        assert partial["intake"]["completed_step"] == 0
        shared_memory = store.add_memory(
            owner,
            "商家项目共享的交付规则",
            scope="project",
            project_id="merchant-a",
            account_id=merchant["id"],
        )
        assert any(item["id"] == shared_memory["id"] for item in store.list_memories(owner, "merchant-a", account_id=studio["id"]))
        personal_memory = store.add_memory(
            owner,
            "只属于比巴克账号的表达偏好",
            scope="personal",
            project_id="merchant-a",
            account_id=merchant["id"],
        )
        assert any(item["id"] == personal_memory["id"] for item in store.list_memories(owner, "merchant-a", account_id=merchant["id"]))
        assert not any(item["id"] == personal_memory["id"] for item in store.list_memories(owner, "merchant-a", account_id=studio["id"]))
        merchant = complete_intake(store, merchant, owner)
        assert merchant["intake"]["status"] == "completed"
        assert store.get_account(merchant["id"], owner)["id"] == merchant["id"]
        try:
            store.get_account(merchant["id"], other_owner)
        except ValueError:
            pass
        else:
            raise AssertionError("private operating account crossed employee boundary")

        draft = store.save_workflow_draft(owner, "merchant-a", {"script": "只属于比巴克"}, merchant["id"])
        assert draft["draft"]["script"] == "只属于比巴克"
        assert store.get_workflow_draft(owner, "merchant-a", studio["id"])["draft"] == {}

        content = store.create_content_item(owner, {"project_id": "merchant-a", "account_id": merchant["id"], "title": "比巴克内容", "body": "正文"})
        assert store.list_content_items(owner, merchant["id"])[0]["id"] == content["id"]
        assert store.list_content_items(owner, studio["id"]) == []
        store.add_metrics(content["id"], owner, {"account_id": merchant["id"], "views": 1200})
        assert store.get_content_item_detail(content["id"], owner, merchant["id"])["metrics"]

        publishing_path = Path(raw_root) / "publishing.json"
        previous_publishing_path = os.environ.get("YUNYU_PUBLISHING_PATH")
        os.environ["YUNYU_PUBLISHING_PATH"] = str(publishing_path)
        try:
            # Tests model an explicitly authorized publisher. Missing roles now
            # fail closed to viewer, matching the public multi-user policy.
            actor = {"sub": owner, "username": owner, "publishing_role": "operator"}
            merchant_platform_account = save_account(
                {"project_id": "merchant-a", "name": "比巴克抖音", "platform": "douyin"},
                actor,
                False,
                merchant["id"],
            )
            studio_platform_account = save_account(
                {"project_id": "studio", "name": "摄影小红书", "platform": "xiaohongshu"},
                actor,
                False,
                studio["id"],
            )
            save_post(
                {
                    "title": "比巴克发布任务",
                    "caption": "只属于比巴克",
                    "platforms": ["douyin"],
                    "account_ids": [merchant_platform_account["id"]],
                },
                "merchant-a",
                actor,
                False,
                merchant["id"],
            )
            merchant_view = list_publishing("merchant-a", actor, False, operating_account_id=merchant["id"])
            studio_view = list_publishing("studio", actor, False, operating_account_id=studio["id"])
            assert [item["name"] for item in merchant_view["accounts"]] == ["比巴克抖音"]
            assert merchant_view["posts"] and not studio_view["posts"]
            assert [item["name"] for item in studio_view["accounts"]] == ["摄影小红书"]
            try:
                list_publishing("merchant-a", actor, False, operating_account_id=studio["id"])
            except Exception:
                pass
        finally:
            if previous_publishing_path is None:
                os.environ.pop("YUNYU_PUBLISHING_PATH", None)
            else:
                os.environ["YUNYU_PUBLISHING_PATH"] = previous_publishing_path

        runtime = ProductionRuntime(store)
        run = runtime.start_run(
            owner,
            "merchant-a",
            "video",
            {"script": "只属于比巴克"},
            lambda _run, emit: (emit("voice", "配音"), {"ok": True})[1],
            account_id=merchant["id"],
        )
        deadline = time.monotonic() + 5
        current = store.get_production_run(run["id"], owner, merchant["id"])
        while current["status"] not in {"completed", "failed"} and time.monotonic() < deadline:
            time.sleep(0.03)
            current = store.get_production_run(run["id"], owner, merchant["id"])
        assert current["status"] == "completed", current
        try:
            store.get_production_run(run["id"], owner, studio["id"])
        except ValueError:
            pass
        else:
            raise AssertionError("production run crossed operating account boundary")
        print("v1.4 multi-account verification passed")


if __name__ == "__main__":
    main()
