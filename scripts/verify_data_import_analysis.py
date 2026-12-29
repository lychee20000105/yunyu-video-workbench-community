from __future__ import annotations

import json
import tempfile
from pathlib import Path

from yunyu_shortvideo_factory.agent_data import analyze_uploaded_file, normalize_uploaded_rows
from yunyu_shortvideo_factory.agent_store import AgentStore


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def main() -> None:
    # Cross the historical 20k processing cutoff without making a large fixture.
    lines = ["平台,标题,发布日期,播放量,点赞,私信,加微,到店,成交,金额"]
    lines.extend(f"新平台,门店内容{i},2026-10-{(i % 28) + 1:02d},{100+i},10,2,1,1,1,99" for i in range(20_005))
    data = ("\n".join(lines) + "\n").encode("utf-8")
    analysis = analyze_uploaded_file("first.csv", data)
    check(analysis["row_count"] == 20_005, "analysis silently truncated rows at the legacy 20k limit")
    check(analysis["data_quality"]["analyzed_row_count"] == 20_005, "data quality row count is incorrect")
    check(analysis["facts"]["platforms"] == {"unknown": 20_005}, "unknown platform was misclassified")
    check("engagement_rate" in analysis["calculations"], "engagement rate was not calculated from present fields")
    check("order_from_visit_rate" in analysis["calculations"], "available funnel fields were not calculated")
    check("by_date" in analysis["calculations"] and analysis["calculations"]["by_date"], "date breakdown is missing")

    partial = analyze_uploaded_file("partial.csv", b"title,views\nOne,10\n")
    check("message_rate" not in partial["calculations"], "missing message field was misreported as a zero rate")
    check(partial["calculations"]["totals"].get("revenue") is None, "missing revenue field should not be synthesized")
    check(any("相关指标" in text for text in partial["inferences"]), "missing metrics are not explained")

    rows = normalize_uploaded_rows("first.csv", "平台,标题,发布日期,播放量\n新平台,门店活动,2026-10-10,100\n".encode("utf-8"))
    check(rows[0]["platform"] == "unknown", "normalization did not preserve unknown platform")
    with tempfile.TemporaryDirectory(prefix="yunyu-data-import-") as raw_root:
        store = AgentStore(Path(raw_root) / "agent.db")
        first = store.import_content_rows("owner-a", rows, "original-name.csv", "project-a", "account-a")
        check(first["created"] == 1 and first["updated"] == 0, "initial import did not create one row")
        content_id = first["content_ids"][0]
        changed_rows = normalize_uploaded_rows("renamed.csv", "平台,标题,发布日期,播放量\n新平台,门店活动,2026-10-10,900\n".encode("utf-8"))
        second = store.import_content_rows("owner-a", changed_rows, "renamed.csv", "project-a", "account-a")
        check(second["created"] == 0 and second["updated"] == 1, "renamed file did not update the matching business record")
        detail = store.get_content_item_detail(content_id, "owner-a", "account-a")
        check(detail["metrics"][0]["metrics"]["views"] == 900.0, "re-import did not update the imported metrics")
        another_account = store.import_content_rows("owner-a", changed_rows, "renamed.csv", "project-a", "account-b")
        check(another_account["created"] == 1, "imports leaked across account scope")
        another_owner = store.import_content_rows("owner-b", changed_rows, "renamed.csv", "project-a", "account-a")
        check(another_owner["created"] == 1, "imports leaked across owner scope")

    print(json.dumps({"ok": True, "checks": 15}, ensure_ascii=False))


if __name__ == "__main__":
    main()
