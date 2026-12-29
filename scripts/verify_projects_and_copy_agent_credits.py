import json
import os
import shutil
from pathlib import Path

from fastapi.testclient import TestClient

from yunyu_shortvideo_factory.credits import CreditLedger
from yunyu_shortvideo_factory.paths import DEFAULT_SHARED_LIBRARY_ROOT, ROOT, TMP_DIR


def main() -> None:
    work_dir = TMP_DIR / "verify_projects_and_copy_agent"
    shutil.rmtree(work_dir, ignore_errors=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    os.environ["YUNYU_PROJECTS_PATH"] = str(work_dir / "projects.json")
    os.environ["YUNYU_LIBRARY_ROOT"] = str(work_dir / "library")
    os.environ["YUNYU_CREDITS_PATH"] = str(work_dir / "credits.json")
    os.environ["YUNYU_AGENT_DB_PATH"] = str(work_dir / "agent.db")
    try:
        verify_projects()
        verify_copy_agent_credits()
        print("OK")
        print(f"work_dir={work_dir}")
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def verify_projects() -> None:
    projects_file = Path(os.environ["YUNYU_PROJECTS_PATH"])
    shared_root = Path(DEFAULT_SHARED_LIBRARY_ROOT)
    projects_file.write_text(
        json.dumps(
            {
                "version": 1,
                "active_project_id": "yunyu",
                "projects": [
                    {
                        "id": "yunyu",
                        "name": "云屿摄影",
                        "library_root": str(shared_root / "项目" / "云屿摄影"),
                    },
                    {
                        "id": "bibake",
                        "name": "比巴客",
                        "library_root": str(shared_root / "项目" / "比巴客"),
                    },
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    import yunyu_shortvideo_factory.app as app_module

    client = TestClient(app_module.app)
    data = client.get("/api/projects").json()
    names = {item["name"] for item in data["projects"]}
    assert {"云屿摄影", "比巴客"}.issubset(names)
    assert data["active_project_id"] == "yunyu"
    assert Path(data["paths"]["library_root"]) == Path(os.environ["YUNYU_LIBRARY_ROOT"]) / "项目" / "云屿摄影"

    yunyu_video_root = Path(data["paths"]["video_library_dir"])
    yunyu_category = yunyu_video_root / "云屿拍摄花絮"
    empty_category = yunyu_video_root / "空文件夹"
    yunyu_category.mkdir(parents=True, exist_ok=True)
    empty_category.mkdir(parents=True, exist_ok=True)
    (yunyu_category / "a.mp4").write_bytes(b"fake")

    categories = client.get("/api/categories").json()
    assert "云屿拍摄花絮" in categories["categories"]
    assert "空文件夹" not in categories["categories"]

    switched = client.post("/api/projects/active", json={"project_id": "bibake"}).json()
    assert switched["active_project_id"] == "bibake"
    assert Path(switched["paths"]["library_root"]) == Path(os.environ["YUNYU_LIBRARY_ROOT"]) / "项目" / "比巴客"
    bibake_video_root = Path(switched["paths"]["video_library_dir"])
    bibake_category = bibake_video_root / "比巴客门店环境"
    bibake_category.mkdir(parents=True, exist_ok=True)
    (bibake_category / "b.mp4").write_bytes(b"fake")

    categories = client.get("/api/categories").json()
    assert "比巴客门店环境" in categories["categories"]
    assert "云屿拍摄花絮" not in categories["categories"]

    created = client.post("/api/projects", json={"name": "测试商家", "library_root": str(Path(os.environ["YUNYU_LIBRARY_ROOT"]) / "custom")}).json()
    created_project = created["created_project"]
    assert created_project["name"] == "测试商家"
    assert created_project["account_count"] == 0
    assert created_project["can_delete"] is True

    renamed = client.patch(f"/api/projects/{created_project['id']}", json={"name": "测试商家已改名"}).json()
    renamed_project = next(item for item in renamed["projects"] if item["id"] == created_project["id"])
    assert renamed_project["name"] == "测试商家已改名"

    account = client.post(
        "/api/accounts",
        json={"project_id": created_project["id"], "name": "项目删除保护账号", "platform": "douyin"},
    ).json()
    assert account["merchant_name"] == "测试商家已改名"
    after_account = client.get("/api/projects").json()
    used_project = next(item for item in after_account["projects"] if item["id"] == created_project["id"])
    assert used_project["account_count"] == 1
    assert used_project["can_delete"] is False
    blocked = client.delete(f"/api/projects/{created_project['id']}")
    assert blocked.status_code == 409

    bibake_root = Path(os.environ["YUNYU_LIBRARY_ROOT"]) / "项目" / "比巴客"
    assert bibake_root.is_dir()
    removed = client.delete("/api/projects/bibake")
    assert removed.status_code == 200, removed.text
    after_delete = removed.json()
    assert "bibake" not in {item["id"] for item in after_delete["projects"]}
    assert after_delete["active_project_id"] != "bibake"
    assert bibake_root.is_dir(), "删除项目选项时不应删除已有素材目录"
    persisted = json.loads(projects_file.read_text(encoding="utf-8"))
    assert "bibake" in persisted["removed_project_ids"]


def verify_copy_agent_credits() -> None:
    import yunyu_shortvideo_factory.app as app_module

    client = TestClient(app_module.app)
    ledger = CreditLedger(default_initial_balance=1000)
    before = ledger.summary()["account"]["balance"]

    original_start = app_module.agent_runtime.start_run
    original_get_run = app_module.agent_store.get_run
    original_list_artifacts = app_module.agent_store.list_artifacts
    try:
        app_module.agent_runtime.start_run = lambda *args, **kwargs: {
            "id": "verify-copy-agent-run",
            "thread_id": "verify-copy-agent-thread",
        }
        app_module.agent_store.get_run = lambda *args, **kwargs: {"status": "completed", "error_text": ""}
        app_module.agent_store.list_artifacts = lambda *args, **kwargs: [{
            "run_id": "verify-copy-agent-run",
            "kind": "copy",
            "content": "keyword_script:hello co",
            "metadata": {"streaming": True},
        }]
        response = client.post("/api/copy-agent", json={"action": "keyword_script", "content": "hello copy agent"}).json()
        assert response["credits"]["charged"] > 0
        assert response["meta"]["run_id"] == "verify-copy-agent-run"
        after = ledger.summary()["account"]["balance"]
        assert after == before - response["credits"]["charged"]

        free = client.post("/api/copy-agent", json={"action": "forbidden_check", "content": "hello"}).json()
        assert free["credits"]["charged"] == 0
        assert ledger.summary()["account"]["balance"] == after

        oversized = client.post("/api/copy-agent", json={
            "action": "keyword_script",
            "content": "hello",
            "extra_prompt": "x" * 16_001,
        })
        assert oversized.status_code == 413
        assert ledger.summary()["account"]["balance"] == after

        def fail_agent(*args, **kwargs):
            del args, kwargs
            raise RuntimeError("verify failure")

        app_module.agent_runtime.start_run = fail_agent
        failed = client.post("/api/copy-agent", json={"action": "keyword_script", "content": "refund me"})
        assert failed.status_code == 400
        assert ledger.summary()["account"]["balance"] == after
    finally:
        app_module.agent_runtime.start_run = original_start
        app_module.agent_store.get_run = original_get_run
        app_module.agent_store.list_artifacts = original_list_artifacts


def work_root() -> Path:
    return Path(os.environ["YUNYU_LIBRARY_ROOT"]).parent


if __name__ == "__main__":
    main()
