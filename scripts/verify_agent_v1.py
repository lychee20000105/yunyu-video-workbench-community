from __future__ import annotations

import csv
import gc
import io
import tempfile
import time
from pathlib import Path

from openpyxl import Workbook

from yunyu_shortvideo_factory.agent_data import analyze_uploaded_file
from yunyu_shortvideo_factory.agent_runtime import AgentRuntime, sse_event_stream
from yunyu_shortvideo_factory.agent_store import AgentStore, CHEAT_SOURCE_REF, OBSIDIAN_INCLUDED_PREFIXES


class StubRuntime(AgentRuntime):
    def _stream_model(self, action, message, history, context, stream_info, preferences=None):
        stream_info["supported"] = True
        if action == "cheat-predict":
            yield """流量区间：1,000-3,000 播放
中枢估计：1,800 播放
置信度：极低，当前没有复盘样本
概率分布：
- 底部（<500）：25%
- 基础盘（500-1,000）：30%
- 命中：25%
- 小爆：15%
- 大爆：5%
一句话判断：钩子明确，但账号基线尚未建立

## 七维盲评
ER=3 / SR=2 / HP=4 / QL=3 / NA=3 / AB=4 / SAT=1

## 推理因素
测试固定结果。

## 锚点对比
N/A，尚无历史样本。

## 反事实场景
如果超过区间，说明钩子贡献被低估。

## 关键校准假设
HP=4 能帮助首轮推荐。

## 复盘
待 T+3 数据。"""
            return
        yield "第一段"
        yield "第二段"

    def _blind_score(self, draft):
        return {
            "scores": {"ER": 3, "SR": 2, "HP": 4, "QL": 3, "NA": 3, "AB": 4, "SAT": 1},
            "evidence": {key: "固定证据" for key in ("ER", "SR", "HP", "QL", "NA", "AB", "SAT")},
            "warnings": ["账号基线尚未建立"],
            "composite": 5.71,
            "scored_by": "isolated-context-v1",
        }


def wait_for_terminal(store: AgentStore, run_id: str, owner: str, account_id: str) -> dict:
    deadline = time.time() + 5
    while time.time() < deadline:
        run = store.get_run(run_id, owner, account_id)
        if run["status"] in {"completed", "failed", "cancelled"}:
            return run
        time.sleep(0.02)
    raise AssertionError("agent run did not finish")


def csv_fixture() -> bytes:
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=["平台", "标题", "播放量", "点赞", "私信", "加微", "到店", "成交", "金额"])
    writer.writeheader()
    writer.writerow({"平台": "抖音", "标题": "婚礼跟拍怎么选", "播放量": 10000, "点赞": 320, "私信": 18, "加微": 8, "到店": 4, "成交": 2, "金额": 3600})
    writer.writerow({"平台": "抖音", "标题": "证件照日常", "播放量": 1000, "点赞": 10, "私信": 1, "加微": 0, "到店": 0, "成交": 0, "金额": 0})
    return output.getvalue().encode("utf-8-sig")


def xlsx_fixture() -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["平台", "标题", "播放量", "成交"])
    sheet.append(["小红书", "宝宝宴拍摄清单", 2300, 1])
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


def main() -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        root = Path(temp)
        store = AgentStore(root / "agent.db")
        account = store.create_account("employee-a", {"project_id": "yunyu", "name": "测试账号", "platform": "douyin"})
        intake_fields = {
            "identity": ("business", "offer"),
            "positioning": ("positioning", "style"),
            "audience": ("audience", "conversion_path"),
            "history": ("history", "baseline"),
            "benchmarks": ("benchmarks", "constraints"),
        }
        for index, (section, fields) in enumerate(intake_fields.items(), start=1):
            account = store.save_account_intake(
                account["id"],
                "employee-a",
                {"payload": {section: {field: f"测试-{index}-{field}" for field in fields}}},
            )
        account_id = account["id"]

        thread = store.create_thread("employee-a", "测试", "yunyu", account_id)
        try:
            store.get_thread(thread["id"], "employee-b")
        except ValueError:
            pass
        else:
            raise AssertionError("private thread leaked across accounts")

        store.add_memory("employee-a", "我喜欢先给结论", pinned=True)
        assert store.list_memories("employee-a")
        assert not store.list_memories("employee-b"), "personal memory leaked across accounts"
        store.add_memory("employee-a", "云屿主做真实事件记录", scope="project")
        assert any(item["scope"] == "project" for item in store.list_memories("employee-b"))

        runtime = StubRuntime(store)
        started = runtime.start_run("employee-a", thread["id"], "帮我写一条婚礼跟拍文案", action="write", account_id=account_id)
        run = wait_for_terminal(store, started["id"], "employee-a", account_id)
        assert run["status"] == "completed", run
        events = store.list_events(started["id"], "employee-a", account_id=account_id)
        assert [event["type"] for event in events].count("message.delta") == 2
        assert next(i for i, event in enumerate(events) if event["type"] == "message.delta") < next(i for i, event in enumerate(events) if event["type"] == "run.completed")
        assert events[-1]["type"] == "run.completed"
        stream = "".join(sse_event_stream(store, started["id"], "employee-a", account_id=account_id))
        assert "event: run.completed" in stream and "第一段" in stream
        resume_after = next(event["sequence"] for event in events if event["type"] == "message.delta")
        resumed = "".join(sse_event_stream(store, started["id"], "employee-a", after=resume_after, account_id=account_id))
        assert "event: run.completed" in resumed and f"id: {resume_after}\n" not in resumed
        assert store.list_artifacts("employee-a", thread["id"], account_id)[0]["content"] == "第一段第二段"
        deadline = time.time() + 2
        while runtime._threads and time.time() < deadline:
            time.sleep(0.02)
        with store._connect() as conn:
            tools = conn.execute("SELECT tool_name, status FROM agent_tool_runs WHERE run_id=?", (started["id"],)).fetchall()
        assert tools and all(row["status"] == "completed" for row in tools)

        predicted_run = runtime.start_run(
            "employee-a",
            thread["id"],
            "给下面这版最终稿做发布前盲预测并锁定记录：\n婚礼跟拍真实感最终稿",
            action="cheat-predict",
            account_id=account_id,
        )
        predicted_status = wait_for_terminal(store, predicted_run["id"], "employee-a", account_id)
        assert predicted_status["status"] == "completed", predicted_status
        predicted_events = store.list_events(predicted_run["id"], "employee-a", account_id=account_id)
        assert any(event["type"] == "tool.completed" and event["payload"].get("tool") == "select_skill" and event["payload"].get("skill") == "cheat-predict" for event in predicted_events)
        assert any(event["type"] == "tool.completed" and event["payload"].get("tool") == "cheat-score-blind" for event in predicted_events)
        predicted_artifact = next(item for item in store.list_artifacts("employee-a", thread["id"], account_id) if item["run_id"] == predicted_run["id"])
        assert predicted_artifact["metadata"]["locked"] is True
        assert predicted_artifact["metadata"]["prediction"]["traffic_range"] == "1,000-3,000 播放"
        locked_record = store.list_predictions("employee-a", predicted_artifact["metadata"]["content_id"], account_id=account_id)[0]
        assert locked_record["scores"]["immutable"] is True
        assert sum(item["probability"] for item in locked_record["scores"]["probabilities"]) == 100
        lifecycle_content_id = predicted_artifact["metadata"]["content_id"]
        shot_run = runtime.start_run("employee-a", thread["id"], "婚礼跟拍真实感最终稿已经拍完了", action="cheat-shoot", account_id=account_id)
        assert wait_for_terminal(store, shot_run["id"], "employee-a", account_id)["status"] == "completed"
        assert store.get_content_item(lifecycle_content_id, "employee-a", account_id)["status"] == "shot"
        publish_run = runtime.start_run("employee-a", thread["id"], "婚礼跟拍真实感最终稿已发布 https://example.com/video 2026-07-12 10:30", action="cheat-publish", account_id=account_id)
        assert wait_for_terminal(store, publish_run["id"], "employee-a", account_id)["status"] == "completed"
        assert store.get_content_item(lifecycle_content_id, "employee-a", account_id)["status"] == "published"
        retro_run = runtime.start_run("employee-a", thread["id"], "婚礼跟拍真实感最终稿 T+3：播放 1.2万，点赞 360，评论 28，分享 16", action="cheat-retro", account_id=account_id)
        assert wait_for_terminal(store, retro_run["id"], "employee-a", account_id)["status"] == "completed"
        assert store.get_content_item(lifecycle_content_id, "employee-a", account_id)["status"] == "retrospected"
        lifecycle_metrics = store.list_metrics("employee-a", lifecycle_content_id, account_id=account_id)[0]["metrics"]
        assert lifecycle_metrics["views"] == 12000 and lifecycle_metrics["likes"] == 360
        observations = store.list_observations(account_id, "employee-a")
        assert observations and observations[0]["source_content_id"] == lifecycle_content_id and observations[0]["status"] == "open"
        updated_observation = store.update_observation(observations[0]["id"], account_id, "employee-a", {"status": "verified", "direction": "matched"})
        assert updated_observation["status"] == "verified" and updated_observation["direction"] == "matched"
        calibration = store.get_calibration_status("employee-a", account_id)
        assert calibration["prediction_count"] == 1 and calibration["calibration_samples"] == 1 and calibration["confidence_label"] == "低"

        older_run = runtime.start_run(
            "employee-a",
            thread["id"],
            "给下面这版最终稿做发布前盲预测并锁定记录：\n全家福不要等所有人都有空",
            action="cheat-predict",
            account_id=account_id,
        )
        assert wait_for_terminal(store, older_run["id"], "employee-a", account_id)["status"] == "completed"
        newer_run = runtime.start_run(
            "employee-a",
            thread["id"],
            "给下面这版最终稿做发布前盲预测并锁定记录：\n证件照也值得认真记录",
            action="cheat-predict",
            account_id=account_id,
        )
        assert wait_for_terminal(store, newer_run["id"], "employee-a", account_id)["status"] == "completed"
        artifacts = store.list_artifacts("employee-a", thread["id"], account_id)
        older_content_id = next(item for item in artifacts if item["run_id"] == older_run["id"])["metadata"]["content_id"]
        newer_content_id = next(item for item in artifacts if item["run_id"] == newer_run["id"])["metadata"]["content_id"]
        assert store.get_content_item(older_content_id, "employee-a", account_id)["title"] == "全家福不要等所有人都有空"
        older_shot = runtime.start_run("employee-a", thread["id"], "全家福不要等所有人都有空已经拍完了", action="cheat-shoot", account_id=account_id)
        assert wait_for_terminal(store, older_shot["id"], "employee-a", account_id)["status"] == "completed"
        assert store.get_content_item(older_content_id, "employee-a", account_id)["status"] == "shot"
        assert store.get_content_item(newer_content_id, "employee-a", account_id)["status"] == "predicted"

        item = store.create_content_item("employee-a", {"platform": "douyin", "title": "测试", "body": "正文", "account_id": account_id})
        first = store.create_prediction(item["id"], "employee-a", {"scores": {"hook": 7}, "prediction_text": "中等", "account_id": account_id})
        second = store.create_prediction(item["id"], "employee-a", {"scores": {"hook": 8}, "prediction_text": "较好", "account_id": account_id})
        assert first["id"] != second["id"], "prediction was overwritten instead of versioned"
        assert len(store.list_predictions("employee-a", item["id"], account_id)) == 2
        store.add_metrics(item["id"], "employee-a", {"account_id": account_id, "views": 1000, "orders": 2})
        assert store.list_metrics("employee-a", item["id"], account_id)[0]["metrics"]["orders"] == 2
        store.create_retrospective(item["id"], "employee-a", "判断基本正确", ["继续验证开头"], account_id)
        assert store.list_retrospectives("employee-a", item["id"], account_id)[0]["learnings"] == ["继续验证开头"]
        rubrics = store.list_rubrics()
        assert len({row["rubric_key"] for row in rubrics}) >= 3
        rubric_dimensions = next(row["dimensions"] for row in rubrics if row["rubric_key"] == "douyin-local-spoken")
        scored_item = store.create_content_item("employee-a", {"platform": "douyin", "title": "rescore sample", "body": "complete scores", "account_id": account_id})
        store.create_prediction(
            scored_item["id"],
            "employee-a",
            {"rubric_key": "douyin-local-spoken", "scores": {label: 4 for label in rubric_dimensions}, "prediction_text": "complete sample", "account_id": account_id},
        )
        upgraded = store.create_rubric_version("douyin-local-spoken", {}, reviewer_configured=False)
        assert upgraded["status"] == "pending_review"
        assert upgraded["validation"]["history_rescore_required"] is True
        assert upgraded["validation"]["historical_sample_count"] >= 1
        assert upgraded["validation"]["rescored_sample_count"] >= 1
        assert upgraded["validation"]["rescore_status"] in {"complete", "needs_evidence"}
        validation = store.get_rubric_validation("douyin-local-spoken", upgraded["version"])
        assert validation["sample_status_counts"]["complete"] >= 1
        skills = store.list_skills()
        assert any(row["key"] == "cheat-score-blind" and row["source_ref"] == CHEAT_SOURCE_REF for row in skills)
        assert any(row["key"] == "yunyu-funnel-analysis" and row["enabled"] for row in skills)

        vault = root / "vault"
        included = vault / OBSIDIAN_INCLUDED_PREFIXES[0]
        included.mkdir(parents=True)
        (included / "品牌.md").write_text("# 云屿定位\n真实记录有温度的时刻", encoding="utf-8")
        internal = vault / "10_内部资料"
        internal.mkdir(parents=True)
        (internal / "密码.md").write_text("不应被检索", encoding="utf-8")
        before = (included / "品牌.md").read_bytes()
        status = store.sync_obsidian(vault)
        assert status["document_count"] == 1
        assert store.search_knowledge("真实记录")
        assert not store.search_knowledge("不应被检索")
        assert (included / "品牌.md").read_bytes() == before, "Obsidian source was modified"

        analysis = analyze_uploaded_file("operations.csv", csv_fixture())
        assert analysis["row_count"] == 2
        assert analysis["field_mapping"]["views"] == "播放量"
        assert analysis["calculations"]["totals"]["orders"] == 2
        assert analysis["facts"]["best_content"]["title"] == "婚礼跟拍怎么选"
        xlsx = analyze_uploaded_file("operations.xlsx", xlsx_fixture())
        assert xlsx["row_count"] == 1 and xlsx["calculations"]["totals"]["views"] == 2300

        del runtime, store
        gc.collect()
        time.sleep(0.1)

    print("agent v1 verification passed")


if __name__ == "__main__":
    main()
