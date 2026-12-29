"""Regression check for legacy account-scoped project bindings."""

from __future__ import annotations

import sqlite3
import tempfile
import gc
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from yunyu_shortvideo_factory.agent_store import AgentStore


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="yunyu-legacy-project-repair-") as temp_dir:
        db = Path(temp_dir) / "agent.db"
        store = AgentStore(db)
        base = store.create_account("local_admin", {"project_id": "yunyu", "name": "真实项目账号"})
        malformed_project_id = f"yunyu::{base['id']}"
        child_merchant_id = "merchant-legacy-child"
        child_account_id = "account-legacy-child"
        timestamp = now()
        with closing(sqlite3.connect(db)) as conn:
            conn.execute(
                "INSERT INTO merchant_projects(id, project_id, name, owner_id, created_at, updated_at) VALUES(?, ?, ?, ?, ?, ?)",
                (child_merchant_id, malformed_project_id, malformed_project_id, "local_admin", timestamp, timestamp),
            )
            conn.execute(
                "INSERT INTO content_accounts(id, merchant_project_id, owner_id, name, platform, status, profile_json, created_at, updated_at) VALUES(?, ?, ?, ?, 'douyin', 'needs_review', '{}', ?, ?)",
                (child_account_id, child_merchant_id, "local_admin", "历史兼容账号", timestamp, timestamp),
            )
            conn.execute(
                "INSERT INTO account_members(account_id, owner_id, role, created_at) VALUES(?, ?, 'owner', ?)",
                (child_account_id, "local_admin", timestamp),
            )
            conn.execute(
                "INSERT INTO account_intake_versions(id, account_id, version, status, completed_step, payload_json, created_at, updated_at) VALUES(?, ?, 1, 'needs_review', 0, '{}', ?, ?)",
                (f"intake-{child_account_id}-v1", child_account_id, timestamp, timestamp),
            )
            conn.commit()

        repaired_store = AgentStore(db)
        repaired = repaired_store.get_account(child_account_id, "local_admin")
        assert repaired["merchant_project_code"] == "yunyu", repaired
        with closing(sqlite3.connect(db)) as conn:
            assert conn.execute("SELECT 1 FROM merchant_projects WHERE id=?", (child_merchant_id,)).fetchone() is None
            bound_project = conn.execute(
                "SELECT m.project_id FROM content_accounts a JOIN merchant_projects m ON m.id=a.merchant_project_id WHERE a.id=?",
                (child_account_id,),
            ).fetchone()
            assert bound_project and bound_project[0] == "yunyu", bound_project
        del repaired_store, store
        gc.collect()
        print("legacy project binding repair passed")


if __name__ == "__main__":
    main()
