"""Verify project-shared and account-private memories at the HTTP boundary."""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient


def main() -> None:
    temp_dir = Path(tempfile.mkdtemp(prefix="yunyu-memory-scope-"))
    os.environ.update(
        {
            "YUNYU_PROJECTS_PATH": str(temp_dir / "projects.json"),
            "YUNYU_AGENT_DB_PATH": str(temp_dir / "agent.db"),
            "YUNYU_LIBRARY_ROOT": str(temp_dir / "library"),
        }
    )
    try:
        from yunyu_shortvideo_factory.app import app

        client = TestClient(app)
        yunyu = client.post("/api/accounts", json={"project_id": "yunyu", "name": "云屿抖音账号"}).json()
        yunyu_other = client.post("/api/accounts", json={"project_id": "yunyu", "name": "云屿小红书账号"}).json()
        bibake = client.post("/api/accounts", json={"project_id": "bibake", "name": "比巴客账号"}).json()
        first_id = yunyu["id"]
        second_id = yunyu_other["id"]
        other_project_id = bibake["id"]

        shared = client.post(
            "/api/agent/memories",
            json={"account_id": first_id, "project_id": "yunyu", "scope": "project", "content": "项目共享交付规则"},
        )
        assert shared.status_code == 200, shared.text
        shared_id = shared.json()["id"]
        second_items = client.get(f"/api/agent/memories?account_id={second_id}").json()["items"]
        assert any(item["id"] == shared_id for item in second_items), second_items

        private = client.post(
            "/api/agent/memories",
            json={"account_id": first_id, "project_id": "yunyu", "scope": "personal", "content": "只属于第一个账号的表达习惯"},
        )
        assert private.status_code == 200, private.text
        private_id = private.json()["id"]
        assert not any(item["id"] == private_id for item in second_items)

        cross_read = client.get(f"/api/agent/memories?account_id={other_project_id}&project_id=yunyu")
        assert cross_read.status_code == 403, cross_read.text
        cross_update = client.post(
            f"/api/agent/memories/{shared_id}",
            json={"account_id": other_project_id, "project_id": "yunyu", "content": "越权修改"},
        )
        assert cross_update.status_code == 403, cross_update.text
        print("memory scope verification passed")
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
