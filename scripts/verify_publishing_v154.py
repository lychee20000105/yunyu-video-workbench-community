from __future__ import annotations

import json
import os
import shutil
import sqlite3
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
TMP = ROOT / "tmp" / "verify_publishing_v154"


def main() -> None:
    shutil.rmtree(TMP, ignore_errors=True)
    TMP.mkdir(parents=True, exist_ok=True)
    legacy_path = TMP / "publishing.json"
    db_path = TMP / "publishing.sqlite3"
    legacy_account_id = "legacy-douyin-account"
    legacy_path.write_text(
        json.dumps(
            {
                "accounts": [
                    {
                        "id": legacy_account_id,
                        "operating_account_id": "op-legacy",
                        "platform": "douyin",
                        "name": "迁移账号",
                        "created_at": "2026-10-01T00:00:00+00:00",
                    }
                ],
                "posts": [
                    {
                        "id": "legacy-post",
                        "operating_account_id": "op-legacy",
                        "title": "迁移任务",
                        "caption": "迁移文案",
                        "platforms": ["douyin"],
                        "account_ids": [legacy_account_id],
                        "status": "scheduled",
                        "scheduled_at": "2026-10-02T00:00:00+00:00",
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    os.environ["YUNYU_PUBLISHING_PATH"] = str(legacy_path)
    os.environ["YUNYU_PUBLISHING_DB_PATH"] = str(db_path)

    try:
        from yunyu_shortvideo_factory.publishing import PublishingStore
        from yunyu_shortvideo_factory.publishing_worker import process_once

        actor = {"sub": "owner", "username": "owner"}
        store = PublishingStore(db_path)
        migration = store.migration_report()
        assert migration["status"] == "completed"
        assert migration["source"]["accounts"] == 1
        assert migration["source"]["posts"] == 1
        assert migration["imported"]["accounts"] == 1
        assert migration["imported"]["jobs"] == 1
        assert migration["validation"]["accounts_count_match"] is True
        assert migration["validation"]["posts_count_match"] is True
        assert migration["validation"]["targets_count_match"] is True
        assert migration["backup_path"] and Path(migration["backup_path"]).exists()
        accounts = store.list_accounts("op-legacy", actor, True)
        assert [item["id"] for item in accounts] == [legacy_account_id]
        migrated_job = store.get_job("legacy-post", "op-legacy", actor, True)
        assert migrated_job["status"] == "queued"
        assert migrated_job["scheduled_at"] == "2026-10-02T00:00:00+00:00"
        assert migrated_job["targets"][0]["publishing_account_id"] == legacy_account_id
        store.set_job_status("legacy-post", "paused", "op-legacy", actor, True, "迁移夹具已验证")

        unique_account = store.save_account(
            {"platform": "douyin", "name": "严格 IP 账号"},
            actor,
            True,
            "op-1",
        )
        unbound_account = store.save_account(
            {"platform": "xiaohongshu", "name": "人工辅助账号"},
            actor,
            True,
            "op-1",
        )
        mismatch_account = store.save_account(
            {"platform": "kuaishou", "name": "出口变化账号"},
            actor,
            True,
            "op-1",
        )
        duplicate_account = store.save_account(
            {"platform": "douyin", "name": "冲突账号"},
            actor,
            True,
            "op-1",
        )

        store.update_probe(unique_account["id"], "op-1", actor, True, {"ok": True, "egress_ip": "203.0.113.10"})
        store.bind_ip(unique_account["id"], "op-1", actor, True, "unique")
        store.update_probe(duplicate_account["id"], "op-1", actor, True, {"ok": True, "egress_ip": "203.0.113.10"})
        try:
            store.bind_ip(duplicate_account["id"], "op-1", actor, True, "unique")
        except ValueError as exc:
            assert "已绑定" in str(exc)
        else:
            raise AssertionError("strict IP reuse was not blocked")

        manual_job = store.save_job(
            {
                "title": "人工辅助任务",
                "caption": "人工发布流程",
                "platforms": ["xiaohongshu"],
                "account_ids": [unbound_account["id"]],
            },
            "yunyu",
            actor,
            True,
            "op-1",
        )
        queued_manual = store.queue_job(manual_job["id"], "op-1", actor, True)
        assert queued_manual["status"] == "queued"
        processed = process_once(store, "verify-worker", 10)
        assert processed["claimed"] == 1, processed
        manual_result = store.get_job(manual_job["id"], "op-1", actor, True)
        assert manual_result["status"] == "needs_manual"
        assert manual_result["targets"][0]["status"] == "ready_manual"
        assert any(event["event_type"] == "account.ip_unbound_risk" for event in store.list_events(manual_job["id"], "op-1", actor, True))
        assert any(event["event_type"] == "job.manual_preflight_required" for event in store.list_events(manual_job["id"], "op-1", actor, True))

        published = store.update_target_status(
            manual_result["targets"][0]["id"],
            "published",
            "op-1",
            actor,
            True,
            "https://example.test/published",
        )
        assert published["status"] == "succeeded"
        assert published["target_summary"]["published"] == 1

        multi_job = store.save_job(
            {"title": "逐账号登记", "account_ids": [unbound_account["id"], duplicate_account["id"]]},
            "yunyu", actor, True, "op-1",
        )
        target_published = store.update_target_status(
            multi_job["targets"][0]["id"], "published", "op-1", actor, True,
            "https://example.test/one-account",
        )
        assert target_published["status"] == "partially_succeeded"
        assert target_published["target_summary"]["published"] == 1
        assert target_published["targets"][1]["status"] == "pending"
        try:
            store.set_job_status(multi_job["id"], "succeeded", "op-1", actor, True)
        except ValueError as exc:
            assert "逐个账号" in str(exc)
        else:
            raise AssertionError("whole-job success marked all publishing targets")

        store.update_probe(mismatch_account["id"], "op-1", actor, True, {"ok": True, "egress_ip": "198.51.100.20"})
        store.bind_ip(mismatch_account["id"], "op-1", actor, True, "unique")
        paused_job = store.save_job(
            {
                "title": "IP 变化任务",
                "caption": "需要暂停的任务",
                "platforms": ["kuaishou"],
                "account_ids": [mismatch_account["id"]],
            },
            "yunyu",
            actor,
            True,
            "op-1",
        )
        store.queue_job(paused_job["id"], "op-1", actor, True)
        store.update_probe(mismatch_account["id"], "op-1", actor, True, {"ok": True, "egress_ip": "198.51.100.21"})
        assert store.get_job(paused_job["id"], "op-1", actor, True)["status"] == "paused"

        stale_job = store.save_job(
            {
                "title": "崩溃恢复任务",
                "caption": "Worker 恢复",
                "platforms": ["douyin"],
                "account_ids": [unique_account["id"]],
            },
            "yunyu",
            actor,
            True,
            "op-1",
        )
        store.queue_job(stale_job["id"], "op-1", actor, True)
        claimed = store.claim_due_jobs("crashed-worker", 10)
        assert any(item["id"] == stale_job["id"] for item in claimed)
        with sqlite3.connect(db_path) as conn:
            conn.execute(
                "UPDATE publishing_jobs SET updated_at='2020-01-01T00:00:00+00:00' WHERE id=?",
                (stale_job["id"],),
            )
        assert stale_job["id"] in store.recover_stale_jobs("recovery-worker", 30)
        assert store.get_job(stale_job["id"], "op-1", actor, True)["status"] == "queued"

        editor = {"sub": "editor", "username": "editor", "publishing_role": "editor"}
        viewer = {"sub": "viewer", "username": "viewer", "publishing_role": "viewer"}
        team_account = store.save_account(
            {"platform": "douyin", "name": "团队发布账号", "scope": "team"},
            actor,
            True,
            "op-roles",
        )
        editor_job = store.save_job(
            {
                "title": "编辑准备任务",
                "caption": "编辑可准备内容",
                "platforms": ["douyin"],
                "account_ids": [team_account["id"]],
            },
            "yunyu",
            editor,
            False,
            "op-roles",
        )
        assert editor_job["status"] == "draft"
        worker = {"sub": "worker-test", "username": "worker-test", "publishing_role": "worker"}
        editor_target_id = editor_job["targets"][0]["id"]
        for action in (
            lambda: store.update_target_status(
                editor_target_id,
                "published",
                "op-roles",
                worker,
                False,
                "https://example.test/should-not-publish",
            ),
            lambda: store.set_job_status(
                editor_job["id"],
                "succeeded",
                "op-roles",
                worker,
                False,
            ),
        ):
            try:
                action()
            except ValueError:
                pass
            else:
                raise AssertionError("worker was allowed to confirm a publishing result")
        try:
            store.queue_job(editor_job["id"], "op-roles", editor, False)
        except ValueError as exc:
            assert "需要" in str(exc)
        else:
            raise AssertionError("editor was allowed to queue a publishing job")
        assert store.list_jobs("op-roles", viewer, False)

        personal_owner = {"sub": "personal-owner", "username": "personal-owner", "publishing_role": "operator"}
        personal_account = store.save_account(
            {"platform": "douyin", "name": "个人发布账号"}, personal_owner, False, "op-roles",
        )
        personal_job = store.save_job(
            {"title": "个人任务", "account_ids": [personal_account["id"]]},
            "yunyu", personal_owner, False, "op-roles",
        )
        assert personal_job["scope"] == "personal"
        assert {item["id"] for item in store.list_jobs("op-roles", personal_owner, False)} == {personal_job["id"], editor_job["id"]}
        assert personal_job["id"] not in {item["id"] for item in store.list_jobs("op-roles", viewer, False)}
        try:
            store.get_job(personal_job["id"], "op-roles", viewer, False)
        except ValueError:
            pass
        else:
            raise AssertionError("viewer read a personal task created by another member")
        try:
            store.save_job(
                {"title": "只读越权", "account_ids": [team_account["id"]]},
                "yunyu",
                viewer,
                False,
                "op-roles",
            )
        except ValueError as exc:
            assert "需要" in str(exc)
        else:
            raise AssertionError("viewer was allowed to create a publishing job")

        store.heartbeat_worker("verify-health", "idle", 2)
        workers = store.health()["workers"]
        assert any(item["worker_id"] == "verify-health" and item["online"] for item in workers)

        with sqlite3.connect(db_path) as conn:
            rows = conn.execute(
                "SELECT payload_json FROM publishing_job_events UNION ALL SELECT payload_json FROM publishing_audit_logs"
            ).fetchall()
        serialized = "\n".join(str(row[0]).lower() for row in rows)
        for forbidden in ("cookie", "token", "password", "代理密码"):
            assert forbidden not in serialized, forbidden

        print("publishing v1.4.55 verification passed")
        print(f"database={db_path}")
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
        os.environ.pop("YUNYU_PUBLISHING_PATH", None)
        os.environ.pop("YUNYU_PUBLISHING_DB_PATH", None)


if __name__ == "__main__":
    main()
