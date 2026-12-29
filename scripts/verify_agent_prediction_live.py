from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path

from yunyu_shortvideo_factory.agent_runtime import AgentRuntime
from yunyu_shortvideo_factory.agent_store import AgentStore


def main() -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        store = AgentStore(Path(temp) / "agent.db")
        runtime = AgentRuntime(store)
        account = store.create_account(
            "live-test",
            {
                "name": "Live prediction account",
                "project_id": "yunyu",
                "platform": "douyin",
                "visibility": "private",
            },
        )
        account_id = account["id"]
        store.save_account_intake(
            account_id,
            "live-test",
            {
                "identity": {"business": "local photography", "offer": "family records"},
                "positioning": {"positioning": "warm local account", "style": "concrete and spoken"},
                "audience": {"audience": "local families", "conversion_path": "comment to consult"},
                "history": {"history": "verified sample account", "baseline": "new account"},
                "benchmarks": {"benchmarks": "local content", "constraints": "do not fabricate cases"},
            },
        )
        thread = store.create_thread("live-test", "真实预测回归", account_id=account_id)
        started = runtime.start_run(
            "live-test",
            thread["id"],
            "给下面这版最终稿做发布前盲预测并锁定记录：小城很多家庭拍全家福，总想着等所有人都有空。可真正值得留下的，从来不是最整齐的一天，而是今天大家还愿意坐在一起。云屿摄影想记录的，就是这种普通但以后很难重来的时刻。",
            action="cheat-predict",
            account_id=account_id,
        )
        deadline = time.time() + 240
        run = store.get_run(started["id"], "live-test", account_id)
        while run["status"] not in {"completed", "failed", "cancelled"} and time.time() < deadline:
            time.sleep(0.1)
            run = store.get_run(started["id"], "live-test", account_id)
        if run["status"] != "completed":
            streamed = "".join(
                str(event["payload"].get("text") or "")
                for event in store.list_events(started["id"], "live-test", account_id=account_id)
                if event["type"] == "message.delta"
            )
            raise AssertionError(f"{run.get('error_text') or run['status']}\n--- streamed ---\n{streamed}")
        artifact = next(item for item in store.list_artifacts("live-test", thread["id"], account_id) if item["run_id"] == started["id"])
        metadata = artifact["metadata"]
        prediction = metadata["prediction"]
        assert metadata["skill_key"] == "cheat-predict"
        assert metadata["locked"] is True
        assert len(prediction["probabilities"]) == 5
        assert sum(item["probability"] for item in prediction["probabilities"]) == 100
        saved = store.list_predictions("live-test", metadata["content_id"], account_id=account_id)
        assert len(saved) == 1 and saved[0]["scores"]["immutable"] is True
        events = store.list_events(started["id"], "live-test", account_id=account_id)
        assert any(event["payload"].get("tool") == "cheat-score-blind" for event in events if event["type"] == "tool.completed")
        print(json.dumps({
            "ok": True,
            "traffic_range": prediction["traffic_range"],
            "center_estimate": prediction["center_estimate"],
            "confidence": prediction["confidence"],
            "composite": prediction["composite"],
            "event_types": [event["type"] for event in events],
        }, ensure_ascii=False))


if __name__ == "__main__":
    main()
